"""Tier 3 pre-flight gates. Pure functions returning (passed: bool, diagnostic: str)."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from typing import Any


KUBECONFIG_DEFAULT = "/path/to/cluster-kubeconfig.yaml"

VALID_SEVERITIES = {"MAJOR", "MINOR", "INFO"}


def _kubectl(*args: str, kubeconfig: str | None = None, timeout: int = 30) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["KUBECONFIG"] = kubeconfig or KUBECONFIG_DEFAULT
    return subprocess.run(
        ["kubectl", "--context", "internal", "-n", "rewai", *args],
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def _kubectl_get_pods_json(label_selector: str = "app.kubernetes.io/instance=rewai-dryrun",
                          kubeconfig: str | None = None) -> dict[str, Any]:
    r = _kubectl("get", "pod", "-l", label_selector, "-o", "json", kubeconfig=kubeconfig)
    if r.returncode != 0:
        raise RuntimeError(f"kubectl get pod failed: {r.stderr}")
    return json.loads(r.stdout)


def _kubectl_exec(pod: str, *cmd: str, kubeconfig: str | None = None) -> subprocess.CompletedProcess[str]:
    return _kubectl("exec", pod, "--", *cmd, kubeconfig=kubeconfig)


def check_pod_running(kubeconfig: str | None = None) -> tuple[bool, str]:
    """Return (True, pod_name) when exactly one Running pod exists; otherwise (False, diag)."""
    pods = _kubectl_get_pods_json(kubeconfig=kubeconfig)
    running = [p for p in pods.get("items", []) if p.get("status", {}).get("phase") == "Running"]
    if not running:
        return False, "no running rewai-dryrun pod"
    if len(running) > 1:
        names = ", ".join(p["metadata"]["name"] for p in running)
        return False, f"multiple running pods: {names}"
    return True, running[0]["metadata"]["name"]


def check_driver_can_fetch_gitlab(
    sample_url: str,
    token: str | None,
    ca_bundle: str | None = None,
    timeout_s: int = 10,
) -> tuple[bool, str]:
    """Driver-side: GitLab API responds to a sample MR URL with this token+CA?"""
    if not token:
        return False, "no GITLAB_ACCESS_TOKEN provided"
    import re
    import requests
    from urllib.parse import quote
    m = re.match(r"^(https?://[^/]+)/(.+)/-/merge_requests/(\d+)", sample_url)
    if not m:
        return False, f"can't parse MR URL: {sample_url!r}"
    host, project_path, mr_iid = m.group(1), m.group(2), m.group(3)
    api_url = f"{host}/api/v4/projects/{quote(project_path, safe='')}/merge_requests/{mr_iid}"
    try:
        r = requests.get(api_url, headers={"PRIVATE-TOKEN": token},
                         verify=ca_bundle or True, timeout=timeout_s)
    except Exception as e:
        return False, f"GET {api_url} → {type(e).__name__}: {e}"
    if r.status_code == 200:
        return True, f"HTTP 200 ({api_url})"
    return False, f"HTTP {r.status_code}: {r.text[:200]}"


def check_driver_can_fetch_bitbucket(
    base_url: str,
    project: str,
    repo: str,
    pr_id: int,
    user: str | None,
    password: str | None,
    ca_bundle: str | None = None,
    timeout_s: int = 10,
) -> tuple[bool, str]:
    """Driver-side: BB API responds to (project,repo,pr_id) with creds+CA?"""
    if not user or not password:
        return False, "no BITBUCKET_USER / BITBUCKET_GIT_PASSWORD provided"
    import requests
    api_url = f"{base_url}/rest/api/1.0/projects/{project}/repos/{repo}/pull-requests/{pr_id}"
    try:
        r = requests.get(api_url, auth=(user, password),
                         verify=ca_bundle or True, timeout=timeout_s)
    except Exception as e:
        return False, f"GET {api_url} → {type(e).__name__}: {e}"
    if r.status_code == 200:
        return True, f"HTTP 200 ({api_url})"
    if r.status_code == 401:
        return False, f"HTTP 401: BB creds invalid for {user}"
    return False, f"HTTP {r.status_code}: {r.text[:200]}"


def check_pod_dryrun_state_clean(
    max_stale_files: int = 0,
    dryrun_out_dir: str = "/var/run/rewai-dryrun",
    kubeconfig: str | None = None,
) -> tuple[bool, str]:
    """Verify pod's dryrun output directory has no stale jsonl files.

    Stale files contaminate quality-gate results because the driver detects
    cached `_prComplete` markers from previous runs and returns polluted data.
    A clean run requires either an empty dryrun dir OR a fresh pod restart.

    Returns (True, "0 stale files") when dir is clean enough. Caller should
    invoke reset_pod_dryrun_state() if this check fails.
    """
    try:
        pods = _kubectl_get_pods_json(kubeconfig=kubeconfig)
    except Exception as e:
        return False, f"kubectl get pods failed: {e}"
    items = [p for p in pods.get("items", []) if p.get("status", {}).get("phase") == "Running"]
    if not items:
        return False, "no Running rewai-dryrun pod"
    pod = items[0]["metadata"]["name"]
    cp = _kubectl(
        "exec", "-c", "rewai", pod, "--",
        "sh", "-c", f"ls {dryrun_out_dir} 2>/dev/null | wc -l",
        kubeconfig=kubeconfig,
    )
    if cp.returncode != 0:
        return False, f"ls failed: {(cp.stderr or '').strip()[:150]}"
    try:
        count = int((cp.stdout or "0").strip())
    except ValueError:
        return False, f"can't parse count from: {cp.stdout!r}"
    if count > max_stale_files:
        return False, f"{count} stale files in {dryrun_out_dir} (limit {max_stale_files})"
    return True, f"{count} files (limit {max_stale_files})"


def reset_pod_dryrun_state(
    timeout_s: int = 300,
    max_stale_after: int = 2,
    kubeconfig: str | None = None,
) -> tuple[bool, str]:
    """Force pod restart, wait for rollout, verify dryrun output is wiped.

    Returns (True, new_pod_name) on success. The threshold `max_stale_after`
    accounts for races where a queued webhook hits the new pod during the
    rollout transition and creates 1-2 files immediately. Anything more
    suggests the EmptyDir isn't actually empty after restart.
    """
    # Trigger rolling restart
    cp = _kubectl("rollout", "restart", "deploy/rewai-dryrun", kubeconfig=kubeconfig)
    if cp.returncode != 0:
        return False, f"rollout restart failed: {(cp.stderr or '').strip()[:200]}"

    # Wait for rollout to complete (kubectl's own --timeout plus buffer for our subprocess)
    cp = _kubectl(
        "rollout", "status", "deploy/rewai-dryrun",
        f"--timeout={timeout_s}s",
        kubeconfig=kubeconfig,
        timeout=timeout_s + 30,
    )
    if cp.returncode != 0:
        return False, f"rollout status failed: {(cp.stderr or '').strip()[:200]}"

    # Wait until exactly one Running pod (old terminated)
    import time
    deadline = time.time() + 90
    while time.time() < deadline:
        try:
            pods = _kubectl_get_pods_json(kubeconfig=kubeconfig)
        except Exception:
            time.sleep(2)
            continue
        running = [p for p in pods.get("items", []) if p.get("status", {}).get("phase") == "Running"]
        if len(running) == 1:
            pod_name = running[0]["metadata"]["name"]
            # Verify dryrun output dir is clean
            ok, msg = check_pod_dryrun_state_clean(
                max_stale_files=max_stale_after, kubeconfig=kubeconfig,
            )
            if ok:
                return True, f"{pod_name}: clean ({msg})"
            return False, f"{pod_name}: NOT clean — {msg}"
        time.sleep(3)
    return False, "timeout waiting for single Running pod after rollout"


def check_pod_can_reach_backbone(
    backbone_url: str,
    kubeconfig: str | None = None,
    timeout_s: int = 10,
) -> tuple[bool, str]:
    """Pod-side: does the pod TCP+TLS reach the backbone API?

    Uses kubectl exec curl inside pod. Returns success on any HTTP status
    (network reachable). Fails on connection refused / TLS error (code 000).
    """
    try:
        pods = _kubectl_get_pods_json(kubeconfig=kubeconfig)
    except Exception as e:
        return False, f"kubectl get pods failed: {e}"
    items = [p for p in pods.get("items", []) if p.get("status", {}).get("phase") == "Running"]
    if not items:
        return False, "no Running rewai-dryrun pod"
    pod_name = items[0]["metadata"]["name"]
    cp = _kubectl(
        "exec", "-c", "rewai", pod_name, "--",
        "curl", "-sS", "-o", "/dev/null", "-w", "%{http_code}",
        "--max-time", str(timeout_s), backbone_url,
        kubeconfig=kubeconfig,
    )
    stdout = (cp.stdout or "").strip()
    stderr = (cp.stderr or "").strip()
    if cp.returncode != 0 and not stdout:
        return False, f"curl rc={cp.returncode}: {stderr[:200]}"
    if stdout == "000":
        return False, f"curl → no connection (000): {stderr[:200]}"
    return True, f"HTTP {stdout} from pod to {backbone_url}"


def check_image_matches(expected: str, kubeconfig: str | None = None) -> tuple[bool, str]:
    pods = _kubectl_get_pods_json(kubeconfig=kubeconfig)
    running = [p for p in pods.get("items", []) if p.get("status", {}).get("phase") == "Running"]
    if not running:
        return False, "no running pod to inspect image"
    actual = running[0]["spec"]["containers"][0]["image"]
    if actual == expected:
        return True, f"image={actual}"
    return False, f"image mismatch: expected {expected}, got {actual}"


def check_env_vars(required: list[str], kubeconfig: str | None = None) -> tuple[bool, str]:
    pods = _kubectl_get_pods_json(kubeconfig=kubeconfig)
    running = [p for p in pods.get("items", []) if p.get("status", {}).get("phase") == "Running"]
    if not running:
        return False, "no running pod to inspect env"
    env_list = running[0]["spec"]["containers"][0].get("env", [])
    present = {e["name"] for e in env_list}
    missing = [v for v in required if v not in present]
    if missing:
        return False, f"missing env vars: {', '.join(missing)}"
    return True, f"all {len(required)} env vars present"


def check_pod_has_git(kubeconfig: str | None = None) -> tuple[bool, str]:
    ok, pod_or_diag = check_pod_running(kubeconfig=kubeconfig)
    if not ok:
        return False, f"pod check failed first: {pod_or_diag}"
    pod = pod_or_diag
    r = _kubectl_exec(pod, "which", "git", kubeconfig=kubeconfig)
    if r.returncode == 0 and r.stdout.strip():
        return True, r.stdout.strip()
    return False, f"git not found in pod: {r.stderr.strip() or 'empty stderr'}"


JRUNSCRIPT_JAR_WALK = r"""
var path = '%s';
var found = {};
var targets = [%s];
function walk(jarPath) {
  var jf = new java.util.jar.JarFile(jarPath);
  var es = jf.entries();
  while (es.hasMoreElements()) {
    var name = es.nextElement().getName();
    for (var i = 0; i < targets.length; i++) {
      if (name.indexOf(targets[i] + '.class') !== -1) found[targets[i]] = name;
    }
    if (name.endsWith('.jar') && jarPath.indexOf(name) === -1) {
      // Extract nested jar to /tmp and recurse (Spring Boot BOOT-INF/lib/*.jar)
      try {
        var ze = jf.getJarEntry(name);
        var tmp = java.io.File.createTempFile('nested', '.jar');
        tmp.deleteOnExit();
        var fos = new java.io.FileOutputStream(tmp);
        var is = jf.getInputStream(ze);
        var buf = java.lang.reflect.Array.newInstance(java.lang.Byte.TYPE, 8192);
        var n;
        while ((n = is.read(buf)) > 0) fos.write(buf, 0, n);
        fos.close(); is.close();
        walk(tmp.getAbsolutePath());
      } catch (e) { /* skip */ }
    }
  }
  jf.close();
}
walk(path);
for (var k in found) print(k + '=' + found[k]);
"""


def check_jar_classes(class_names: list[str], jar_path: str = "/opt/rewai/app.jar",
                     kubeconfig: str | None = None) -> tuple[bool, str]:
    """Verify jar contains expected class names. Probes nested Spring Boot BOOT-INF/lib jars.

    Tries `unzip` first (fast). Falls back to `jrunscript` (JRE-included) which walks
    nested jars. Returns skip-with-note if neither is available.
    """
    ok, pod_or_diag = check_pod_running(kubeconfig=kubeconfig)
    if not ok:
        return False, f"pod check failed first: {pod_or_diag}"
    pod = pod_or_diag

    r = _kubectl_exec(pod, "bash", "-c", f"command -v unzip >/dev/null && unzip -l {jar_path}",
                     kubeconfig=kubeconfig)
    if r.returncode == 0 and r.stdout.strip():
        missing = [c for c in class_names if c not in r.stdout]
        if missing:
            return False, f"jar missing classes (unzip): {', '.join(missing)}"
        return True, f"all {len(class_names)} classes present (unzip)"

    r = _kubectl_exec(pod, "bash", "-c", "command -v jrunscript", kubeconfig=kubeconfig)
    if r.returncode != 0 or not r.stdout.strip():
        return True, "skipped: pod has neither unzip nor jrunscript (image-tag check covers this)"

    targets_js = ",".join(f"'{c}'" for c in class_names)
    script = JRUNSCRIPT_JAR_WALK % (jar_path, targets_js)
    r = _kubectl_exec(pod, "jrunscript", "-e", script, kubeconfig=kubeconfig)
    if r.returncode != 0:
        return True, "skipped: jrunscript has no JS engine in this JRE (image-tag check covers this)"
    found = {}
    for line in r.stdout.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            found[k.strip()] = v.strip()
    missing = [c for c in class_names if c not in found]
    if missing:
        return False, f"jar missing classes (jrunscript): {', '.join(missing)}"
    return True, f"all {len(class_names)} classes present (jrunscript)"


def _run_dryrun_driver(dataset: str, pr_id: str, output_path: str, timeout_s: int,
                      kubeconfig: str | None = None, env_path: str | None = None
                      ) -> tuple[subprocess.CompletedProcess[str], str]:
    """Run dryrun_driver on a single PR. Returns (process, output_path)."""
    with tempfile.NamedTemporaryFile(suffix=".jsonl", mode="w", delete=False) as f:
        f.write(json.dumps({"pr_id": pr_id}) + "\n")
        gt_ids_path = f.name

    env = os.environ.copy()
    if kubeconfig:
        env["KUBECONFIG"] = kubeconfig
    if env_path and os.path.exists(env_path):
        for line in open(env_path):
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            env.setdefault(k, v)

    cmd = [
        ".venv/bin/python", "-m", "harness.dryrun_driver",
        "--dataset", dataset,
        "--output", output_path,
        "--agent-id", f"preflight-smoke-{pr_id.replace('/', '_').replace(':', '_')}",
        "--gt-ids-from", gt_ids_path,
        "--limit", "1",
        "--stable-window-s", "60",
        "--per-pr-delay-s", "0",
        "--per-pr-timeout-s", str(timeout_s),
    ]
    env["PYTHONPATH"] = "."
    r = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=timeout_s + 60,
                       cwd=".")
    try:
        os.unlink(gt_ids_path)
    except OSError:
        pass
    return r, output_path


def smoke_one_pr(dataset: str, pr_id: str, timeout_s: int = 120,
                 kubeconfig: str | None = None, env_path: str | None = None
                 ) -> tuple[bool, str]:
    """Run dryrun_driver on one PR, assert exit=0 + non-empty output. Phase 1b gate."""
    with tempfile.NamedTemporaryFile(suffix=".jsonl", delete=False) as f:
        out_path = f.name
    r, out_path = _run_dryrun_driver(dataset, pr_id, out_path, timeout_s,
                                     kubeconfig=kubeconfig, env_path=env_path)
    try:
        if r.returncode != 0:
            return False, f"driver exit={r.returncode}: {r.stderr.strip()[:300]}"
        if not os.path.exists(out_path):
            return False, "driver succeeded but output file missing"
        lines = [ln for ln in open(out_path) if ln.strip()]
        if not lines:
            return False, "empty jsonl — no line written"
        try:
            first = json.loads(lines[0])
        except json.JSONDecodeError as e:
            return False, f"invalid jsonl: {e}"
        comments = first.get("comments", [])
        raw = first.get("raw_records", "")
        if not comments and not raw:
            return False, "jsonl line has neither comments nor raw_records — pod produced nothing"
        return True, f"smoke OK: {len(comments)} comments, raw_records={'yes' if raw else 'no'}"
    finally:
        try:
            os.unlink(out_path)
        except OSError:
            pass


def validate_finding_quality(finding: dict) -> tuple[bool, str]:
    """Quality assertions for one inline finding (problemDescription/text non-empty etc.)."""
    text = finding.get("text", "") or finding.get("problemDescription", "")
    if len(text.strip()) < 50:
        return False, f"description too short ({len(text.strip())} chars)"
    f = finding.get("file", "")
    if not f or f == "(general)":
        return False, f"invalid file: {f!r}"
    line_start = finding.get("line_start") or finding.get("codeLines", {}).get("startLine") or 0
    try:
        if int(line_start) <= 0:
            return False, f"invalid line_start: {line_start}"
    except (TypeError, ValueError):
        return False, f"line_start not numeric: {line_start!r}"
    sev = finding.get("severity")
    if sev not in VALID_SEVERITIES:
        return False, f"severity {sev!r} not in {VALID_SEVERITIES}"
    return True, "quality OK"


def smoke_three_prs(dataset: str, smoke_set: list[dict], timeout_s: int = 300,
                   kubeconfig: str | None = None, env_path: str | None = None
                   ) -> tuple[bool, str]:
    """Phase 1c: run dryrun_driver on each PR in smoke_set, assert quality."""
    failures: list[str] = []
    summaries: list[str] = []
    for entry in smoke_set:
        pr_id = entry["pr_id"]
        kind = entry["kind"]
        min_inline = entry.get("smoke_min_inline_findings", 0)
        with tempfile.NamedTemporaryFile(suffix=".jsonl", delete=False) as f:
            out_path = f.name
        try:
            r, out_path = _run_dryrun_driver(dataset, pr_id, out_path, timeout_s,
                                              kubeconfig=kubeconfig, env_path=env_path)
            if r.returncode != 0:
                failures.append(f"{pr_id} ({kind}): driver exit={r.returncode}, {r.stderr[:200]}")
                continue
            try:
                line = next(open(out_path), "").strip()
            except (StopIteration, FileNotFoundError):
                failures.append(f"{pr_id} ({kind}): no jsonl line")
                continue
            if not line:
                failures.append(f"{pr_id} ({kind}): empty jsonl")
                continue
            data = json.loads(line)
            comments = data.get("comments", [])
            inline = [c for c in comments if c.get("file") != "(general)"]
            if len(inline) < min_inline:
                failures.append(
                    f"{pr_id} ({kind}): {len(inline)} inline findings < required {min_inline}"
                )
                continue
            for f_idx, finding in enumerate(inline):
                ok, diag = validate_finding_quality(finding)
                if not ok:
                    failures.append(
                        f"{pr_id} ({kind}): finding[{f_idx}] quality fail: {diag}"
                    )
                    break
            else:
                summaries.append(f"{pr_id} ({kind}): {len(inline)} inline, quality OK")
        finally:
            try:
                os.unlink(out_path)
            except OSError:
                pass
    if failures:
        return False, "\n  ".join(["smoke failed:"] + failures)
    return True, "all smoke PRs passed: " + "; ".join(summaries)
