# W18-3d: Matcher sensitivity analysis

Цель: проверить, не являются ли наблюдаемые Δ артефактом строгого matching threshold.

`harness/matching.py` сопоставляет `AgentComment` с GT-finding по двум осям:
- **line overlap** — допуск в строках (default ±3)
- **semantic similarity** — cosine между текстами (default 0.75)

Если real-world finding'и описаны менее точно, строгий matcher может занижать TP во всех агентах. Но если он занижает **по-разному** — Δ скомпрометирован.

## Sensitivity к matcher

| matcher (tol, sim) | juror (TP/FP) | full (TP/FP) | v1 (TP/FP) | Δ full TP | Δ v1 TP |
|---|---|---|---|---:|---:|
| ±3, 0.75 (default) | 16/80 | 8/49 | 14/22 | −8 | −2 |
| ±5, 0.65 | 17/79 | 10/47 | 15/21 | −7 | −2 |
| ±10, 0.55 | 20/76 | 12/45 | 15/21 | −8 | −5 |
| ±10, 0.40 | 20/76 | 12/45 | 15/21 | −8 | −5 |

## Δ vs juror при разных matcher'ах

| Сравнение | tol±3, 0.75 | tol±5, 0.65 | tol±10, 0.55 |
|---|---|---|---|
| **full** ΔP | −0.026 | **−0.002** | **+0.002** |
| **full** ΔR | −0.078 | −0.069 | −0.078 |
| **v1** ΔP | **+0.222** | **+0.240** | **+0.208** |
| **v1** ΔR | −0.020 | −0.020 | −0.049 |

## Выводы

### 1. ΔP full vs juror — артефакт строгого matcher'а

Меняется от −0.026 до +0.002 в зависимости от matcher'а. По сути **разница в precision реально =0** между full и juror. Утверждение «full хуже precision» НЕ выдерживает sensitivity check. Корректная формулировка: **«full pipeline даёт сопоставимую precision»**.

### 2. ΔR full vs juror — реальный, robust

Стабильно −0.069 до −0.078 при всех matcher'ах. Tools/RAG/sub-processors **реально теряют ~8 pp recall** по сравнению с голым промптом. В сочетании с W18-3c (65% getFileContent fail) — это атрибутируется **rewAI tool-call bug**, не концептуальному недостатку tools.

### 3. ΔP v1 vs juror — робастный +21..24pp

Меняется от +0.208 до +0.240 при всех matcher'ах. **Главный защитимый результат** не зависит от настройки matching. v1 reflection wrapper статистически и пропорционально улучшает precision при любом разумном threshold.

### 4. ΔR v1 vs juror — мизерный

От −0.020 до −0.049. В пределах шума (см. W18-3a bootstrap p=0.395). v1 не теряет recall — выкидывает только шум.

## Влияние на нарратив

- **Утверждение «full hurts precision»** — отозвано. Корректное: «full и juror сравнимы по precision».
- **Утверждение «full теряет recall»** — крепкое (robust к matcher, и атрибуция через W18-3c).
- **Утверждение «v1 +21pp precision»** — крепкое (robust к matcher + bootstrap-significant).

## Threats-to-validity

- При **tol=±10, sim=0.4** (очень слабый matcher) числа стабилизируются — это потолок информации в данных. Если хотим точнее — нужна **ручная разметка matched/unmatched** на 50-100 примерах для калибровки matcher.
- На малой выборке (29 PR, 102 GT) sensitivity sweep тоже под шумом ±0.04. Sensitivity check — необходимое, но не достаточное условие robustness.
