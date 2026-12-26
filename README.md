# eval-desk · 模拟面试 Prompt A/B 评测工作台

**[点击体验在线交互看板 ↗](https://dggf030218-a11y-eval-desk-streamlit-app-q65ksg.streamlit.app/)**

内置 431 金融复试的 12 组离线 Mock 数据，打开即可体验，无需 API Key。公开看板的备注由访客共享，请勿填写个人信息。

## 一次 Prompt 改动，哪些题变好了？

考生说“负债越多税盾越大，所以全负债必然最优”，听起来流畅，却忽略了财务困境成本。模拟面试的 AI 考官可能给出高分，还把原题又问了一遍。把评分要求写严以后，又要检查简短但正确的答案有没有被误伤，以及返回格式是否仍能被产品读取。

eval-desk 让两个版本评价同一批回答。先看整体指标，再回到具体题目核对评分和追问，最后结合用量决定下一步测什么。

**建议先看两条样本**

1. 在 **Bad Case 诊断台** 选择 **F102**。标准区间是 20–32 分，A 给出 62 分并重复题干，B 给出 26 分并转向利息税盾的应用。
2. 筛选 **`invalid_json`** 查看 **F107**。A 只返回半截 JSON。即使考生答对了，产品也无法展示完整反馈。
3. 点击顶部 **导出当前实验 Markdown 报告**，下载 `eval_report_run_<id>.md`。报告包含当前实验的汇总、失败原因和已保存备注，筛选不会缩小导出范围。

## 怎么评

| 环节 | 做法 | 要回答的问题 |
|---|---|---|
| 黄金测试集 | [12 条合成样本](datasets/sufe431_golden.jsonl)覆盖公司金融、投资学、国际金融、简历深挖，各 3 条。正常回答 6 条，流畅但答错、过短、离题各 2 条 | 新版纠正了哪些误判，又误伤了哪些正确回答？ |
| 成对比较 | [v1](prompts/interview_431/v1_baseline.yaml)按整体表现判断，[v2](prompts/interview_431/v2_strict_rubric.yaml)先核验概念与方向，按表现分档，指出缺口并用新案例追问。两版沿用相同的 JSON 要求 | 改动是否改善了评分与追问？ |
| [确定性规则](src/eval_desk/evaluators/plugins/interview_431.py) | 校验四个字段、每题分数区间、追问文字相似度和 3 秒时限。清理标点与空格后，追问为空或相似度 ≥ 0.85 就标错 | 哪个环节让结果不可用？ |
| [可选 LLM 裁判](src/eval_desk/evaluators/llm_judge.py) | 用 `--judge` 给非空输出追加 1–5 分专业度与理由，独立展示，不改变规则通过率。离线裁判仅给模拟分 | 格式合格的反馈是否值得人工复核？ |
| 成本监控 | 同时记录输入和输出 Token、耗时与估算费用。启用软裁判时计入额外用量和费用 | 减少一次误判要多花多少？ |

## A/B 实测 · 内置 Mock

下表来自默认顺序的 12 条样本，未启用额外裁判。模拟器读取标注，固定在 A 的第 2 条和第 7 条注入错误。**这些结果验证评测流程能识别预设问题，无法证明真实模型使用 v2 后也会得到同样提升。**

| 指标 | A · v1_baseline | B · v2_strict_rubric | B 相对 A |
|---|---:|---:|---:|
| 规则通过率 | 83.33%（10/12） | 100%（12/12） | +16.67 个百分点 |
| 区间命中率 | 90.91%（10/11） | 100%（12/12） | +9.09 个百分点 |
| MAE，分 ↓ | 3.91 | 0.67 | −3.24 分 |
| JSON 结构有效率 | 91.67%（11/12） | 100%（12/12） | +8.33 个百分点 |
| 平均追问相似度 ↓ | 0.20 | 0.11 | −0.09 |
| 平均延迟 | 733.50 ms | 733.50 ms | 持平 |
| **估算 Token 总量** | **2,321** | **3,050** | **+729（31.41%）** |

**为什么分母不同？** 规则通过率和结构有效率包含全部请求。F107 的 A 输出无法解析，所以只有 11 条能计算区间命中率、追问相似度和 MAE。MAE 取评分与每题标注区间中点的绝对差，再求平均。

**值得上线吗？** 本轮 B 多通过两题，估算 Token 增加约三成，Mock 费用为零。真实决策还需固定模型、用留出的样本重复盲评，分开统计严重误判与正常答案误伤，再按输入和输出单价核算每场面试的增量费用。

## 本地启动

在仓库根目录用 Windows PowerShell 执行。需要 Python 3.11 或更高版本。已有虚拟环境和依赖时，只运行最后一行即可。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -e ".[test]"
.\.venv\Scripts\python.exe -m streamlit run streamlit_app.py --server.address 127.0.0.1
```

打开 [本地看板](http://127.0.0.1:8501)。若 SQLite 中还没有面试实验，看板会自动创建一组离线 A/B。后续打开复用历史记录。部署到 Streamlit Community Cloud 时选择 `main` 分支和 `streamlit_app.py`。云端本地数据库丢失后会重新生成演示数据，历史备注不会恢复。

<details>
<summary>复现实验、导出报告与调用真实模型</summary>

```powershell
$desk = ".\.venv\Scripts\eval-desk.exe"
& $desk list-scenarios
& $desk run-ab --scenario interview_431 --prompt-a prompts/interview_431/v1_baseline.yaml --prompt-b prompts/interview_431/v2_strict_rubric.yaml --dataset datasets/sufe431_golden.jsonl --mock
# 将 1 替换为上一步打印的 Run ID
& $desk export-report --run-id 1
.\.venv\Scripts\python.exe -m pytest -q
```

- CLI 默认输出到 `reports/run_ID.md`，可用 `--output` 自定义路径。数据默认写入 `eval.sqlite3`，可通过 `EVAL_DB` 修改。
- 真实调用前，将 [.env.example](.env.example) 复制为本地 `.env`，配置 `OPENAI_API_KEY`、`OPENAI_MODEL` 和可选的 `OPENAI_BASE_URL`，再去掉 `--mock`。输入会发送给配置的服务，启用 `--judge` 还会发送模型回答。请先脱敏，不要提交密钥和数据库。
- 在 `.env` 设置每百万 Token 的美元单价 `INPUT_USD_PER_MILLION` 和 `OUTPUT_USD_PER_MILLION`，未配置时费用显示为零。无用量数据时按 UTF-8 字节数除以 3 向上取整估算 Token。
- `--concurrency` 默认为 6。主请求延迟不含排队和软裁判耗时。调用失败会记录 `request_error` 并保留本轮结果。

</details>

## 架构与扩展

```mermaid
flowchart LR
  D[样本与两版 Prompt] --> R[EvalRunner 并发执行]
  R --> M[真实模型或 Mock]
  M --> E[场景规则裁判]
  P[插件注册表] --> E
  M -.可选.-> J[LLM 专业度裁判]
  E --> S[(SQLite)]
  J --> S
  S --> V[共享指标汇总]
  V --> U[Streamlit 看板]
  V --> T[Markdown 报告]
  U -->|人工备注| S
```

[注册表](src/eval_desk/evaluators/registry.py)自动发现插件。每个插件负责样本校验、裁判规则和可选的模拟输出，返回统一的通过状态、指标、错误标签与原因。看板从指标字典生成卡片和图表，新增场景无需改执行引擎或看板。

<details>
<summary>如何在 5 分钟内新增评测插件</summary>

在 src/eval_desk/evaluators/plugins/ 下创建 echo.py。插件目录自动导入，只放可信代码。引擎与看板无需改动。

```python
import json
from typing import Any
from ..base import BaseEvaluator, Case, EvalResult, result
from ..registry import register_evaluator

@register_evaluator("echo")
class Echo(BaseEvaluator):
    labels = {"exact": "完全匹配率"}

    def validate_case(self, case: Case) -> None:
        if not isinstance(case.input.get("text"), str) or not isinstance(case.ground_truth.get("answer"), str):
            raise ValueError("需要 text 和 answer 字符串")

    def evaluate(self, case: Case, output: Any, latency_ms: float) -> EvalResult:
        valid = isinstance(output, dict) and isinstance(output.get("text"), str)
        ok = valid and output["text"] == case.ground_truth["answer"]
        metrics = {"schema_valid": float(valid)}
        if valid:
            metrics["exact"] = float(ok)
        return result(metrics, {} if ok else {"mismatch": "文本不匹配"}, latency_ms)

    def mock(self, case: Case, variant: str, index: int) -> str:
        return json.dumps({"text": case.input["text"] if variant == "strict" else ""})
```

以下 PowerShell 命令会创建演示数据和两个 YAML 并运行。重启已运行的看板以加载新文件。

```powershell
'{"case_id":"e1","category":"demo","input":{"text":"hi"},"ground_truth":{"answer":"hi"},"edge_case_tag":"normal"}' | Set-Content echo.jsonl -Encoding utf8
'scenario: echo','version: v1','variant: baseline','system: Return a JSON object with text','user: "{input}"' | Set-Content a.yaml -Encoding utf8
(Get-Content a.yaml) -replace 'v1','v2' -replace 'baseline','strict' -replace 'with text','with text copied exactly' | Set-Content b.yaml -Encoding utf8
.\.venv\Scripts\eval-desk.exe list-scenarios
.\.venv\Scripts\eval-desk.exe run-ab --scenario echo --prompt-a a.yaml --prompt-b b.yaml --dataset echo.jsonl --mock
```

扩展测试参照 tests/test_desk.py。每个插件实例会在同一批次共享，避免保存随样本变化的可变状态。

</details>
