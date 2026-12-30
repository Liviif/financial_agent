# Financial Agent V12

Python 金融计量学解题与评测桌面应用。输入题目和数据，程序调用模型编写并执行分析脚本，再根据单独提供的参考答案评分。支持查看逐题结果、历史批次和分析文件。

## 快速开始

建议使用 Windows 64 位和 Python 3.11 或 3.12。在含 app.py 的目录打开 PowerShell。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe check_demo.py
```

离线检查会用 pandas 独立复算六项指标，并验证题号匹配、正确答案得分和错误答案拒绝。看到六行 OK 即通过。此检查不调用模型，也不代表模型实测得分。

## 桌面演示

```powershell
.\.venv\Scripts\python.exe app.py
```

1. 在界面输入自己的 API Key，或在启动前设置环境变量 ZHIPU_API_KEY。默认使用智谱接口和 glm-5.4，需有相应访问权限。可用 FINANCE_BASE_URL 指定兼容接口。模型名在 settings.py 中配置。.env.example 仅供参考，程序不会自动加载它。
2. 题目选择 example/questions.md，数据只选择 example/prices.csv，参考答案单独选择 example/answers.md。不要把整个 example 目录当作数据上传。
3. 启动批量解题，查看逐题答案与得分。默认输出到项目下的 agent_results，可在启动前设置 FINANCE_OUTPUT_DIR 指向自己的结果目录。

## 示例口径

121 个模拟工作日包含 120 组日收益率。资产与基准均从 100 起步，数据由伪随机过程生成，未按交易所节假日调整。六题涵盖累计收益率、日均收益率、年化波动率、最大回撤、跑赢基准比例和含截距 OLS 贝塔。

题目和答案用相同的 Markdown 标题编号（如 ### Q01）。单值评分写成 `@numeric 目标值 绝对容差`。例如 `@numeric 2.30% 0.005` 的容差为 0.005 个百分点。单位必须一致。示例答案仅适用于随包模拟数据。

## 使用边界

在线解题会向模型服务发送题目和数据相关信息，可能产生费用。程序会在本机执行模型生成的 Python，建议在隔离环境中运行，只处理获授权的内容。请勿提交密钥、本地配置、私人题库或运行记录。发布版省略了内部回放、历史测评与原始测试材料。
