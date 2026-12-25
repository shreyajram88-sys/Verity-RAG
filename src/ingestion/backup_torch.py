"""The version of PyTorch used to read PDFs while Windows blocks the usual one.

It is the official build without graphics card support, kept in `torch-cpu` in the data folder.
Only the process that reads PDFs uses it, from its start: two versions cannot share a process.
"""

import logging
import os
from functools import lru_cache
from importlib.util import find_spec
from pathlib import Path

from src.retriever.encoders import torch_blocked

log = logging.getLogger(__name__)


def reader_environment(settings) -> dict[str, str] | None:
    """What the PDF reading process is started with; None for the same as this one."""
    folder = Path(settings.data_dir) / "torch-cpu"
    if not (folder / "torch").is_dir() or not torch_blocked():
        return None
    log.warning("PDFs will be read with the backup version of PyTorch, without the graphics card")
    paths = [str(folder), os.environ.get("PYTHONPATH", "")]
    return {**os.environ, "PYTHONPATH": os.pathsep.join(filter(None, paths))}


@lru_cache(maxsize=1)
def allow_plain_torchvision() -> None:
    """Let torchvision load when Windows blocks its compiled file.

    Reading PDFs needs only its Python code, but that will not load unless one operator from the
    compiled file is at least declared. Calling that operator would still fail.
    """
    import torch

    spec = find_spec("torchvision")
    compiled = Path(spec.origin).with_name("_C.pyd") if spec and spec.origin else None
    if compiled is None or not compiled.is_file():
        return
    try:
        torch.ops.load_library(str(compiled))
    except OSError as error:
        log.warning("using torchvision without its compiled file: %s", error)
        global _declared  # the declaration lasts as long as this object
        _declared = torch.library.Library("torchvision", "DEF")
        _declared.define("nms(Tensor dets, Tensor scores, float iou_threshold) -> Tensor")
