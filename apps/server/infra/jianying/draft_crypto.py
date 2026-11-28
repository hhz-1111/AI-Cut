"""调剪映自己的 videoeditor.dll 解密草稿。

**为什么能读加密草稿**：剪映从 6.0 起把 `draft_content.json` 存成密文，
但加解密是它自己的 DLL 提供的。所以这里不逆向算法、不分发 DLL、
不传第三方服务器 —— 直接调剪映自己的实现。

**安全边界**（都实测过）：

  · **只读**：解密结果只留在内存里，绝不写回草稿目录
  · **子进程隔离**：ctypes 调 C++ 导出符号，ABI 不匹配会崩掉整个进程，
    所以真正的调用在子进程里做，崩了也只崩子进程
  · **不看剪映版本**：符号找得到就用，找不到就给明确的报错

实测支持剪映 11.5.0.14471 和 11.6.0.14552（两个版本的 DLL 大小不同，
但解密结果完全一致）。
"""

import ctypes
import json
import os
import subprocess
import sys
from pathlib import Path

#: 剪映解密用的 C++ 导出符号（MSVC 修饰名）。找不到就说明版本不兼容。
DECRYPT_SYMBOL = (
    "?decrypt@EncryptUtils@lvve@@QEAA?AV?$basic_string@DU?$char_traits@D@std@@"
    "V?$allocator@D@2@@std@@AEBV34@0AEA_N@Z"
)

DLL_NAME = "videoeditor.dll"

#: 常见安装位置。用户也可以用环境变量 JY_INSTALL_DIR 指定。
COMMON_ROOTS = (
    r"D:\JianyingPro",
    r"C:\Program Files\JianyingPro",
    r"C:\Program Files (x86)\JianyingPro",
)


class DraftError(RuntimeError):
    """读草稿失败。消息要说人话，指明是哪一步、怎么办。"""


def find_install_dir(explicit: str | Path | None = None) -> Path:
    """找剪映安装目录（里面有 videoeditor.dll）。

    顺序：显式指定 → 环境变量 → 常见位置下的各个版本目录。
    多版本并存时按目录名倒序（版本号大的优先），但**不看剪映在跑哪个**。
    """
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit))
    env = os.environ.get("JY_INSTALL_DIR")
    if env:
        candidates.append(Path(env))
    for root in COMMON_ROOTS:
        base = Path(root)
        if not base.is_dir():
            continue
        candidates.append(base)
        candidates.extend(sorted((p for p in base.iterdir() if p.is_dir()),
                                 reverse=True))

    for candidate in candidates:
        if (candidate / DLL_NAME).is_file():
            return candidate
    raise DraftError(
        "找不到剪映安装目录（要能看见 videoeditor.dll）。"
        "可以设环境变量 JY_INSTALL_DIR 指向剪映的版本目录，"
        f"比如 {COMMON_ROOTS[0]}\\11.5.0.14471"
    )


def decrypt_draft(path: Path, install_dir: Path) -> dict:
    """解密草稿主文件，返回明文 JSON。

    **只读**：结果只在内存里返回，不落到草稿目录。
    """
    raw = Path(path).read_bytes()
    plain = decrypt_bytes(raw, install_dir)
    try:
        return json.loads(plain.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise DraftError(
            f"{Path(path).name} 解密出来的不是合法 JSON。"
            "可能这个剪映版本的加密格式变了。"
        ) from exc


def decrypt_bytes(raw: bytes, install_dir: Path) -> bytes:
    """调 DLL 解密。**隔离在子进程里做**，因为 ABI 不匹配会崩进程。

    ⚠️ 子进程的 stdout 会被污染：videoeditor.dll 初始化时会往 stdout 打印
    自己的版本号（实测有 `bytenn espresso version` 之类）。
    所以子进程先写一行长度标记，父进程按标记切 —— 不能假设 stdout 全是数据。
    """
    command = [sys.executable, str(Path(__file__).resolve()),
               "--decrypt-stdin", str(install_dir)]
    done = subprocess.run(command, input=raw, capture_output=True, timeout=120)
    if done.returncode != 0:
        detail = done.stderr.decode("utf-8", "replace").strip()
        raise DraftError(f"解密子进程失败：{detail or '没有更多信息'}")
    return _cut_by_marker(done.stdout)


def _cut_by_marker(output: bytes) -> bytes:
    """按长度标记从子进程输出里切出真正的明文。

    标记形如 `PYJY<字节数>`，它**不一定在开头** —— DLL 的打印会插在前面。
    """
    marker = output.find(b"PYJY")
    if marker < 0:
        raise DraftError("解密子进程没给出长度标记，输出被意外干扰了")
    end_of_line = output.find(b"\n", marker)
    if end_of_line < 0:
        raise DraftError("解密子进程的长度标记不完整")
    try:
        expected = int(output[marker + 4:end_of_line])
    except ValueError as exc:
        raise DraftError("解密子进程的长度标记不是数字") from exc

    body = output[end_of_line + 1:]
    if len(body) < expected:
        raise DraftError(
            f"解密数据不完整：标记说 {expected} 字节，实际只收到 {len(body)} 字节"
        )
    return body[:expected]


class _MsvcStringData(ctypes.Union):
    _fields_ = [("small", ctypes.c_char * 16), ("ptr", ctypes.c_void_p)]


class _MsvcString(ctypes.Structure):
    """MSVC 的 std::string 内存布局。videoeditor.dll 的返回值是这个形状。"""

    _fields_ = [("data", _MsvcStringData), ("size", ctypes.c_ulonglong),
                ("capacity", ctypes.c_ulonglong)]


def _load_dll(install_dir: Path):
    if sys.platform != "win32":
        raise DraftError("读剪映草稿只支持 Windows")
    if ctypes.sizeof(ctypes.c_void_p) != 8:
        raise DraftError("读剪映草稿需要 64 位 Python")

    old_cwd = Path.cwd()
    old_path = os.environ.get("PATH", "")
    os.environ["PATH"] = f"{install_dir}{os.pathsep}{old_path}" if old_path else str(install_dir)
    cookie = os.add_dll_directory(str(install_dir))
    try:
        os.chdir(install_dir)
        try:
            return ctypes.WinDLL(str(install_dir / DLL_NAME),
                                 winmode=0x100 | 0x200 | 0x800 | 0x400)
        except OSError as exc:
            raise DraftError(
                f"加载 videoeditor.dll 失败：{exc}。"
                "确认剪映没在运行中占用它，或者换一个剪映版本目录。"
            ) from exc
    finally:
        os.chdir(old_cwd)
        os.environ["PATH"] = old_path
        del cookie


def _decrypt_in_process(raw: bytes, install_dir: Path) -> bytes:
    dll = _load_dll(install_dir)
    try:
        symbol = getattr(dll, DECRYPT_SYMBOL)
    except AttributeError as exc:
        raise DraftError(
            "videoeditor.dll 里找不到解密符号 —— 这个剪映版本不兼容。"
            "换一个版本目录，或者用像素量测那条路。"
        ) from exc

    prototype = ctypes.WINFUNCTYPE(
        ctypes.POINTER(_MsvcString), ctypes.c_void_p,
        ctypes.POINTER(_MsvcString), ctypes.POINTER(_MsvcString),
        ctypes.POINTER(_MsvcString), ctypes.POINTER(ctypes.c_bool))
    decrypt = prototype(ctypes.cast(symbol, ctypes.c_void_p).value)

    payload, _keep_a = _make_arg(raw)
    params, _keep_b = _make_arg(b"{}")
    out = _MsvcString()
    ok = ctypes.c_bool(False)
    decrypt(None, ctypes.byref(out), ctypes.byref(payload),
            ctypes.byref(params), ctypes.byref(ok))
    result = _take_string(out)
    if not ok.value or not result:
        raise DraftError("解密返回失败（ok 标志为假）。这个版本的加密格式可能变了。")
    return result


def _make_arg(data: bytes):
    """把 bytes 摆成 MSVC std::string 的形状。短字符串走栈上小字符串布局。"""
    buffer = None
    value = _MsvcString()
    value.size = len(data)
    if len(data) < 16:
        value.capacity = 15
        ctypes.memset(ctypes.addressof(value.data), 0, 16)
        if data:
            ctypes.memmove(ctypes.addressof(value.data), data, len(data))
    else:
        buffer = ctypes.create_string_buffer(data)
        value.capacity = len(data)
        value.data.ptr = ctypes.cast(buffer, ctypes.c_void_p).value
    return value, buffer


def _take_string(value: _MsvcString) -> bytes:
    size = int(value.size)
    if size > (1 << 32):
        raise DraftError(f"解密返回的长度不合理：{size}")
    if value.capacity < 16:
        return ctypes.string_at(ctypes.addressof(value.data), size)
    if not value.data.ptr:
        raise DraftError("解密返回了空指针")
    return ctypes.string_at(value.data.ptr, size)


def main(argv: list[str] | None = None) -> int:
    """子进程入口：从 stdin 读密文，往 stdout 写「长度标记 + 明文」。

    单独做成命令是为了**隔离崩溃** —— 调 C++ 导出符号 ABI 不匹配时
    会直接终结进程，隔离掉就不会带走主进程。
    """
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 2 or args[0] != "--decrypt-stdin":
        print("这是内部命令，用法：--decrypt-stdin <剪映安装目录>", file=sys.stderr)
        return 2

    raw = sys.stdin.buffer.read()
    out = sys.stdout.buffer
    try:
        plain = _decrypt_in_process(raw, Path(args[1]))
    except DraftError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    out.write(b"PYJY%d\n" % len(plain))
    out.write(plain)
    out.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
