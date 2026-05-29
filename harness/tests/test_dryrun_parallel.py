import json

from harness.dryrun_parallel import (
    main,
    merge_jsonl_files,
    spawn_workers,
    split_prs_into_buckets,
)


def test_split_returns_n_buckets():
    prs = [f"pr{i}" for i in range(10)]
    buckets = split_prs_into_buckets(prs, n=4)
    assert len(buckets) == 4


def test_split_balanced_sizes():
    prs = [f"pr{i}" for i in range(10)]
    buckets = split_prs_into_buckets(prs, n=4)
    sizes = [len(b) for b in buckets]
    # 10 / 4 = 2.5 → 3,3,2,2 in round-robin
    assert sorted(sizes) == [2, 2, 3, 3]


def test_split_preserves_all_prs_no_dups():
    prs = [f"pr{i}" for i in range(52)]
    buckets = split_prs_into_buckets(prs, n=8)
    flat = [pr for b in buckets for pr in b]
    assert sorted(flat) == sorted(prs)
    assert len(set(flat)) == 52


def test_split_deterministic_for_same_input():
    prs = [f"pr{i}" for i in range(20)]
    a = split_prs_into_buckets(prs, n=4)
    b = split_prs_into_buckets(prs, n=4)
    assert a == b


def test_split_n_larger_than_prs_gives_empty_extras():
    prs = ["pr1", "pr2"]
    buckets = split_prs_into_buckets(prs, n=5)
    assert len(buckets) == 5
    assert sum(len(b) for b in buckets) == 2


def test_merge_jsonl_preserves_records(tmp_path):
    a = tmp_path / "a.jsonl"
    b = tmp_path / "b.jsonl"
    a.write_text('{"pr_id":"pr1"}\n{"pr_id":"pr2"}\n', encoding="utf-8")
    b.write_text('{"pr_id":"pr3"}\n', encoding="utf-8")
    out = tmp_path / "merged.jsonl"
    n = merge_jsonl_files([str(a), str(b)], str(out))
    assert n == 3
    text = out.read_text(encoding="utf-8")
    assert text.count("\n") == 3
    assert '"pr1"' in text and '"pr2"' in text and '"pr3"' in text


def test_merge_jsonl_skips_missing_inputs(tmp_path):
    a = tmp_path / "a.jsonl"
    a.write_text('{"pr_id":"pr1"}\n', encoding="utf-8")
    missing = tmp_path / "missing.jsonl"
    out = tmp_path / "merged.jsonl"
    n = merge_jsonl_files([str(a), str(missing)], str(out))
    assert n == 1


def test_merge_jsonl_skips_blank_lines(tmp_path):
    a = tmp_path / "a.jsonl"
    a.write_text('{"pr_id":"pr1"}\n\n{"pr_id":"pr2"}\n', encoding="utf-8")
    out = tmp_path / "merged.jsonl"
    n = merge_jsonl_files([str(a)], str(out))
    assert n == 2


def test_spawn_workers_invokes_correct_subprocess(monkeypatch, tmp_path):
    """spawn_workers should spawn one subprocess per bucket with --selection + --out flags."""
    calls = []

    class FakePopen:
        def __init__(self, args, **kwargs):
            calls.append(args)
            self.returncode = 0

        def wait(self):
            return 0

    monkeypatch.setattr("subprocess.Popen", FakePopen)

    selection_files = [tmp_path / f"sel_{i}.jsonl" for i in range(3)]
    out_files = [tmp_path / f"out_{i}.jsonl" for i in range(3)]
    for sf in selection_files:
        sf.write_text('{"pr_id":"pr_x"}\n', encoding="utf-8")

    rcs = spawn_workers(
        selection_files=[str(p) for p in selection_files],
        out_files=[str(p) for p in out_files],
        stable_window_s=300,
        per_pr_timeout_s=1200,
        base_local_port=18080,
    )
    assert rcs == [0, 0, 0]
    assert len(calls) == 3
    used_ports = []
    for i, (call_args, sf, of) in enumerate(zip(calls, selection_files, out_files)):
        joined = " ".join(call_args)
        assert "--selection" in joined
        assert str(sf) in joined
        assert "--out" in joined
        assert str(of) in joined
        assert "--stable-window-s" in joined
        assert "300" in joined
        assert "--per-pr-timeout-s" in joined
        assert "1200" in joined
        # each worker gets a different --local-port
        port_idx = call_args.index("--local-port")
        used_ports.append(call_args[port_idx + 1])
    assert sorted(used_ports) == ["18080", "18081", "18082"]


def test_spawn_workers_raises_on_arg_length_mismatch(tmp_path):
    with __import__("pytest").raises(ValueError, match="same length"):
        spawn_workers(
            selection_files=["a.jsonl"],
            out_files=["a.jsonl", "b.jsonl"],
        )


def test_cli_splits_writes_buckets_and_merges(tmp_path, monkeypatch):
    """End-to-end: CLI reads golden, writes N selection files, fake spawn produces fake outputs, merge produces final jsonl."""

    def fake_spawn(selection_files, out_files, **kw):
        for of in out_files:
            with open(of, "w", encoding="utf-8") as f:
                f.write('{"pr_id":"fake","raw_records":""}\n')
        return [0] * len(out_files)

    monkeypatch.setattr("harness.dryrun_parallel.spawn_workers", fake_spawn)

    golden = tmp_path / "golden.jsonl"
    with open(golden, "w") as f:
        for i in range(6):
            f.write(json.dumps({"pr_id": f"gitlab:fake/x!{i}"}) + "\n")

    out = tmp_path / "out.jsonl"
    work = tmp_path / "work"

    rc = main([
        "--golden", str(golden),
        "--out", str(out),
        "--n", "3",
        "--work-dir", str(work),
    ])
    assert rc == 0
    assert out.exists()
    content = out.read_text(encoding="utf-8")
    # 3 buckets × 1 fake record = 3 records
    assert content.count("\n") == 3

    # Verify selection_<i>.jsonl files were created in work_dir
    sel_files = list(work.glob("selection_*.jsonl"))
    assert len(sel_files) == 3
    # Each selection should be balanced (2 PRs)
    for sf in sel_files:
        lines = [l for l in sf.read_text().splitlines() if l.strip()]
        assert len(lines) == 2


def test_cli_handles_candidate_schema_with_metadata_pr_id(tmp_path, monkeypatch):
    """selection.jsonl uses Candidate schema where pr_id is at metadata.pr_id."""

    def fake_spawn(selection_files, out_files, **kw):
        for of in out_files:
            with open(of, "w") as f:
                f.write('{"pr_id":"x"}\n')
        return [0] * len(out_files)

    monkeypatch.setattr("harness.dryrun_parallel.spawn_workers", fake_spawn)

    golden = tmp_path / "golden.jsonl"
    with open(golden, "w") as f:
        for i in range(4):
            # Candidate-schema record
            f.write(json.dumps({"metadata": {"pr_id": f"gitlab:fake/x!{i}"}, "files": []}) + "\n")

    rc = main([
        "--golden", str(golden),
        "--out", str(tmp_path / "out.jsonl"),
        "--n", "2",
        "--work-dir", str(tmp_path / "work"),
    ])
    assert rc == 0


def test_cli_returns_nonzero_when_any_worker_fails(tmp_path, monkeypatch):
    def fake_spawn(selection_files, out_files, **kw):
        # First worker succeeds, second fails
        for of in out_files:
            with open(of, "w") as f:
                f.write('{"pr_id":"x"}\n')
        return [0, 2]

    monkeypatch.setattr("harness.dryrun_parallel.spawn_workers", fake_spawn)

    golden = tmp_path / "golden.jsonl"
    with open(golden, "w") as f:
        f.write('{"pr_id":"pr1"}\n{"pr_id":"pr2"}\n')

    rc = main([
        "--golden", str(golden),
        "--out", str(tmp_path / "out.jsonl"),
        "--n", "2",
        "--work-dir", str(tmp_path / "work"),
    ])
    assert rc == 2
