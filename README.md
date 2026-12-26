# eval-desk

本地、成对的 Prompt 回归评测。每行样本在同一实验内分别跑 A、B，按场景注册的裁判生成规则结果，另可追加专业度软评分。内置 431 金融复试模拟面试场景，提供 12 条合成样本。

## Windows PowerShell 快速开始

在仓库根目录执行。需要 Python 3.11+，以下命令不需要激活脚本。已有 .venv 可跳过创建，已有 .env 时请保留原配置。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -e ".[test]"
if (!(Test-Path .env)) { Copy-Item .env.example .env }
$desk = ".\.venv\Scripts\eval-desk.exe"
& $desk list-scenarios
& $desk run-ab --scenario interview_431 --prompt-a prompts/interview_431/v1_baseline.yaml --prompt-b prompts/interview_431/v2_strict_rubric.yaml --dataset datasets/sufe431_golden.jsonl --mock
# 新数据库从 1 开始，已有历史时请按实际 Run ID 导出
& $desk export-report --run-id 1
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m streamlit run streamlit_app.py --server.address 127.0.0.1
```

浏览器打开 http://127.0.0.1:8501 。侧栏选择场景和实验。错误筛选匹配任一标签，显示同一 case 的两版输出。备注按实验、样本、版本保存，重新导出报告即可包含最新备注。默认报告写入 reports/run_ID.md，可用 `--output path.md` 指定位置。

## Streamlit Community Cloud

选择仓库的 `main` 分支，入口填写 `streamlit_app.py`。根目录 requirements.txt 列出运行依赖，无需配置 API Key。看板首次打开时，若库中没有 interview_431 实验，会自动用内置数据离线运行一次 A/B。重复访问沿用历史记录。云端本地数据库丢失时会重新生成示例，无法恢复此前的备注。公开实例中的实验和备注由访客共享，请勿填写敏感信息。

## 运行方式与数据边界

- 离线必须显式传 `--mock`。模拟器读取标注和 YAML 的 variant，按文件顺序定点注入错误。面试每 12 条中第 2 条漂移并重复追问，第 7 条损坏 JSON。strict 走理想路径。结果用于检查流程，不能证明 Prompt 实际提升。
- 真实模式在根目录 .env 填写 OPENAI_API_KEY、OPENAI_MODEL 和可选 OPENAI_BASE_URL（含兼容端点前缀，如 /v1），去掉 `--mock`。系统已设置的同名环境变量优先。Prompt 只插入 input，线上请求会向所配置服务传送输入，请先脱敏。不要把密钥写进 YAML 或日志。未配置 Key 时拒绝线上运行。
- `--concurrency 6` 控制在途任务数，范围 1–100。SDK 超时配置 45 秒，最多重试两次。请求失败按条记录 request_error，保留本轮并返回退出码 1。业务不通过本身不会导致 CLI 异常。输入、重复 ID 和场景在发请求前校验。
- `--judge` 为非空输出增加一次专业度评审，发送输入与原始回答，线上使用同一模型。离线使用 MockJudgeClient。软分 1–5 和理由写入 judge，不改变硬通过率。软裁判失败单独记录，不以模拟分填补线上缺失值。
- 费用按 (输入 tokens × INPUT_USD_PER_MILLION + 输出 tokens × OUTPUT_USD_PER_MILLION) / 1,000,000 美元估算。两项默认 0，请按实际费率填写。总量和费用包含软裁判，主请求延迟单列，不含排队和软裁判时间。无 usage 时按 UTF-8 字节数 / 3 向上取整近似。失败请求的未知用量无法计费。
- EVAL_DB 默认当前目录 eval.sqlite3，WAL 模式，单次实验完成后事务写入。数据库包含完整输入、标注、返回与备注，未加密。限制本地文件权限，分享报告前检查内容。请在项目根目录运行，样本与 Prompt 作为可编辑外部文件提供。

## 架构

```mermaid
flowchart LR
  CLI[Typer CLI] --> R[EvalRunner]
  D[JSONL + YAML] --> R
  R --> C[AsyncOpenAI / MockLLMClient]
  C --> E[场景规则裁判]
  P[plugins 自动发现] --> G[registry]
  G --> E
  C -.可选.-> J[专业度裁判]
  J --> S[(SQLite)]
  E --> S
  S --> M[共享指标汇总]
  M --> T[Markdown]
  M --> U[Streamlit + Plotly]
  U -->|人工备注| S
```

## 指标口径

- 每版规则通过率 = 无硬错误条数 / 全部条数。严格 JSON 校验，拒绝多余字段、字符串冒充数字和布尔值。无效结构或调用失败计入结构有效率分母，不填造业务分。各指标独立取算术平均，报告括号为有效条数。全部缺失显示为缺项。延迟严格大于 3000 ms 标记 high_latency。
- 面试 score 为 0–100，闭区间命中记 1。MAE 为预测与标注区间中点的绝对误差均值。去标点、空格、折叠大小写后用 SequenceMatcher，比例 ≥ 0.85 判重复，不检测语义改写。
- 插件动态指标应避免与 pass_rate、latency_ms、total_tokens、cost_usd、professionalism 重名。可在插件 labels 提供显示名称。

## 如何在 5 分钟内新增评测插件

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
