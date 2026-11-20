"""在同一目录完成 Markdown 写入后替换原文件，读者始终看到完整内容。"""
from pathlib import Path
from tempfile import NamedTemporaryFile


def refresh_excerpt(text, block, previous):
    """再次加入摘录时，只更新仍与原快照完全相同的文字。"""
    if block in text or not previous:
        return text
    for old in previous:
        if old in text:
            return text.replace(old, block, 1)
    raise ValueError("这篇笔记里的摘录经过手动编辑，已保留你的修改。点击笔记中的出处可查看最新批注。")


def write_markdown(path, text):
    stream = NamedTemporaryFile(dir=Path(path).parent, suffix=".tmp", delete=False)
    temp = Path(stream.name)
    try:
        with stream:
            stream.write(text.encode("utf-8"))
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)
