"""L4D2 模组管理器入口。运行：py -3 l4d2_manager.py"""
import sys


def main():
    try:
        from l4d2mm.webui import main as web_main
        web_main()
    except Exception as exc:  # noqa: BLE001
        # WebView2 / pywebview 不可用时退回旧的 tkinter 界面
        print(f"[webui] {type(exc).__name__}: {exc}", file=sys.stderr)
        from l4d2mm.ui import main as tk_main
        tk_main()


if __name__ == "__main__":
    main()
