"""让 `app` 包在任意工作目录下都可导入（夹具从仓库根跑也能收集）。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
