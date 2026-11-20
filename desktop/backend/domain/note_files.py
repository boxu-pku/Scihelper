"""在同一目录完成 Markdown 写入后替换原文件，读者始终看到完整内容。"""
from pathlib import Path
from tempfile import NamedTemporaryFile


def write_markdown(path, text):
    stream = NamedTemporaryFile(dir=Path(path).parent, suffix=".tmp", delete=False)
    temp = Path(stream.name)
    try:
        with stream:
            stream.write(text.encode("utf-8"))
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)
