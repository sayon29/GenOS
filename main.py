import argparse
import logging
import sys
from genos.config import Settings


def main():
    parser = argparse.ArgumentParser(description='GenOS native application launcher')
    parser.add_argument('--mock', action='store_true', help='Generate deterministic local demo applications without cloud access')
    parser.add_argument('--llm-diagnostics', action='store_true',
                        help='Print sanitized Gemini request/error facts, excluding prompts, responses and credentials')
    args = parser.parse_args()
    if args.llm_diagnostics:
        # Enable only our sanitized adapter logger, never SDK/HTTP debug logs.
        logger = logging.getLogger('genos.llm.gemini_provider')
        logger.setLevel(logging.DEBUG)
        logger.propagate = False
        logger.addHandler(logging.StreamHandler())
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
