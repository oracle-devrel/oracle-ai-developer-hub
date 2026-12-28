"""Where to reach Ollama."""
import os


def ollama_host() -> str:
    """``OLLAMA_HOST`` as a URL. Ollama itself also accepts it without a scheme."""
    host = os.getenv('OLLAMA_HOST') or 'http://127.0.0.1:11434'
    if '://' not in host:
        host = f'http://{host}'
        if ':' not in host.removeprefix('http://'):
            host += ':11434'
    return host.rstrip('/')
