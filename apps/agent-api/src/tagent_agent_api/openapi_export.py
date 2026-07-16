import json
import sys
from pathlib import Path

from .main import app


def main() -> None:
    """导出稳定 OpenAPI，供契约审查与后续类型生成器使用。"""
    target = Path(__file__).resolve().parents[4] / "packages/api-contracts/openapi.json"
    rendered = json.dumps(app.openapi(), ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if "--check" in sys.argv:
        if not target.exists() or target.read_text(encoding="utf-8") != rendered:
            raise SystemExit(
                "OpenAPI 契约已过期，请运行 uv run python -m tagent_agent_api.openapi_export"
            )
        return
    target.write_text(rendered, encoding="utf-8")


if __name__ == "__main__":
    main()
