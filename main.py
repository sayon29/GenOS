import argparse
import sys
from genos.config import Settings


def main():
    parser = argparse.ArgumentParser(description='GenOS native application launcher')
    parser.add_argument('--mock', action='store_true', help='Generate deterministic local demo applications without cloud access')
    args = parser.parse_args()
    try:
        settings = Settings.load(mode='mock' if args.mock else None)
    except ValueError:
        parser.error('Invalid configuration. Check GENOS_MODE, LLM_TIMEOUT_SECONDS and LLM_MAX_RETRIES.')
    from PySide6.QtWidgets import QApplication
    from genos.manager import ApplicationManager
    from genos.launcher import Launcher
    app = QApplication(sys.argv[:1])
    app.setApplicationName('GenOS')
    window = Launcher(settings, ApplicationManager(settings.data_dir))
    window.show()
    return app.exec()


if __name__ == '__main__':
    sys.exit(main())
