import os
from pathlib import Path

API_KEY = os.getenv("ZHIPU_API_KEY")
BASE_URL = os.getenv("FINANCE_BASE_URL", "https://open.bigmodel.cn/api/paas/v4/")
MODEL = "glm-5.4"
OUTPUT_DIR = Path(os.getenv("FINANCE_OUTPUT_DIR") or Path(__file__).resolve().parent / "agent_results").expanduser().resolve()
CODE_TIMEOUT = 120
