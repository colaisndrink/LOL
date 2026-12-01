"""Desktop release entry point and offline bundle verification."""
import sys

from app.ui.desktop import LolDesktopApp, main


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--self-test":
        import json
        import ssl
        from pathlib import Path

        class OfflineApp(LolDesktopApp):
            def refresh_all(self, *_args):
                pass

        window = OfflineApp()
        window.withdraw()
        window.update()
        ssl.create_default_context()
        result = {"ok": True, "frozen": bool(getattr(sys, "frozen", False)),
                  "tk": window.tk.call("info", "patchlevel"), "ssl": ssl.OPENSSL_VERSION}
        window.destroy()
        Path(sys.argv[2]).write_text(json.dumps(result, indent=2), encoding="utf-8")
    else:
        main()
