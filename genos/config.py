import os
from dataclasses import dataclass, field
from pathlib import Path
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Settings:
    mode: str = 'live'
    provider: str = 'gemini'
    model: str = 'gemini-3.1-flash-lite'
    api_key: str = field(default='', repr=False)
    timeout: float = 60
    max_retries: int = 2
    data_dir: Path = PROJECT_ROOT / 'data'

    @classmethod
    def load(cls, mode=None):
        load_dotenv(PROJECT_ROOT / '.env', override=False)
        path = Path(os.getenv('GENOS_DATA_DIR', './data')).expanduser()
        settings = cls(
            mode=mode or os.getenv('GENOS_MODE', 'live'),
            provider=os.getenv('LLM_PROVIDER', 'gemini'),
            model=os.getenv('LLM_MODEL', 'gemini-3.1-flash-lite'),
            api_key=os.getenv('GEMINI_API_KEY', ''),
            timeout=float(os.getenv('LLM_TIMEOUT_SECONDS', '60')),
            max_retries=int(os.getenv('LLM_MAX_RETRIES', '2')),
            data_dir=(path if path.is_absolute() else PROJECT_ROOT / path).resolve(),
        )
        if settings.mode not in ('live', 'mock'):
            raise ValueError('GENOS_MODE must be live or mock.')
        if not 0 < settings.timeout <= 300 or not 0 <= settings.max_retries <= 5:
            raise ValueError('Timeout must be 0–300 seconds; retries must be 0–5.')
        return settings
