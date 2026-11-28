"""HTTP 请求的统一出口：每次请求都按**当前**代理设置新建 opener。

为什么不用 `urllib.request.urlopen` 的全局 opener：它在第一次请求时就把当时的
系统代理读进来缓存住。长驻服务里用户中途开关 VPN/代理后，旧代理地址一直生效，
表现成 `[WinError 10061] 由于目标计算机积极拒绝，无法连接`，必须重启服务才好。
这里每次请求重新 `build_opener`，当前代理改了立刻生效。
"""

import urllib.request

#: 没有显式代理时，build_opener 会用当前的 getproxies()（系统代理/环境变量）。
def opener(proxy: str = ""):
    """按当前设置造一个 opener；显式 proxy 只给单个客户端用，不碰全局。"""
    if not proxy:
        return urllib.request.build_opener()
    return urllib.request.build_opener(
        urllib.request.ProxyHandler({"http": proxy, "https": proxy}))


def open_url(request: urllib.request.Request, timeout: float):
    """发一次请求；每次都新建 opener，不缓存代理。"""
    return opener().open(request, timeout=timeout)
