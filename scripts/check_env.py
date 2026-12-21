"""Import installed libraries, report CUDA, and look for Windows code-integrity blocks.

Run after every install:  .\\.venv\\Scripts\\python.exe -m scripts.check_env
"""

import importlib
import subprocess
import sys

# Modules are checked once their distribution is installed.
MODULES = {
    "pymupdf": "pymupdf",
    "pydantic-settings": "pydantic_settings",
    "numpy": "numpy",
    "torch": "torch",
    "torchvision": "torchvision",
    "docling": "docling.document_converter",
    "docling-parse": "docling_parse.pdf_parser",
    "docling-ibm-models": "docling_ibm_models.tableformer.data_management.tf_predictor",
    "opencv-python-headless": "cv2",
    "rapidocr": "rapidocr",
    "onnxruntime": "onnxruntime",
    "sentence-transformers": "sentence_transformers",
    "transformers": "transformers",
    "qdrant-client": "qdrant_client",
    "fastembed": "fastembed",
    "fastapi": "fastapi",
    "uvicorn": "uvicorn",
    "httpx": "httpx",
}

BLOCK_QUERY = (
    "Get-WinEvent -FilterHashtable @{LogName='Microsoft-Windows-CodeIntegrity/Operational';"
    "Id=3033,3077;StartTime=(Get-Date).AddHours(-24)} -ErrorAction SilentlyContinue |"
    "Where-Object { $_.Message -match 'python|\\\\\\.venv' } |"
    "ForEach-Object { $_.Message -replace '\\s+',' ' } | Sort-Object -Unique"
)


def installed(distribution: str) -> bool:
    from importlib.metadata import PackageNotFoundError, version

    try:
        version(distribution)
    except PackageNotFoundError:
        return False
    return True


def main() -> int:
    sys.dont_write_bytecode = True
    failures = 0
    for distribution, module in MODULES.items():
        if not installed(distribution):
            continue
        try:
            importlib.import_module(module)
            print(f"ok    {module}")
        except Exception as error:  # report every failure, not just the first
            failures += 1
            print(f"FAIL  {module}: {type(error).__name__}: {error}")

    if installed("torch") and "torch" in sys.modules:
        torch = sys.modules["torch"]
        name = torch.cuda.get_device_name(0) if torch.cuda.is_available() else "none"
        print(f"torch {torch.__version__}, CUDA device: {name}")

    result = subprocess.run(
        ["powershell", "-NoProfile", "-Command", BLOCK_QUERY],
        capture_output=True, text=True, check=False,
    )
    blocks = result.stdout.strip()
    print("code-integrity blocks in the last 24 h:", blocks or "none found")
    return 1 if failures or blocks else 0


if __name__ == "__main__":
    raise SystemExit(main())
