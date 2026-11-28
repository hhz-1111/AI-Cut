"""工程仓库的接口。

domain 的转换器和 API 都只认这个接口，不认"存哪儿"。
现在只有一个实现（存 JSON 文件，见 infra/project/files.py），
将来上数据库时换实现，调用方一行不用改。

接口故意窄：**只要这五个方法**。多一个方法，将来每个实现都要跟着写一遍。
"""

from .models import KIND_REWORK, ProjectRecord


class ProjectNotFound(LookupError):
    """工程不存在。消息要说人话，带上 id。"""


class VersionConflict(RuntimeError):
    """版本冲突：别人已经改过了。

    带上服务端当前的版本号，前端才能提示"已被其他窗口修改，要不要刷新"。
    """

    def __init__(self, message: str, server_version: int) -> None:
        super().__init__(message)
        self.server_version = server_version


class ProjectRepository:
    """工程的存取。这是接口，具体实现见 infra。"""

    def create(self, title: str, timeline: dict,
               kind: str = KIND_REWORK) -> ProjectRecord:
        raise NotImplementedError

    def get(self, project_id: str) -> ProjectRecord:
        raise NotImplementedError

    def list_all(self, kind: str = "") -> list[ProjectRecord]:
        """按最后修改时间倒序 —— 列表页要的是"最近在改的排前面"。

        kind 非空时只列这一类；老工程没有 kind，按时间轴里的数字人回链归位。
        """
        raise NotImplementedError

    def save_timeline(self, project_id: str, timeline: dict, version: int) -> ProjectRecord:
        """整体替换时间轴。version 必须和服务端当前版本一致，否则报冲突。"""
        raise NotImplementedError

    def set_status(self, project_id: str, status: str) -> ProjectRecord:
        """改工程状态（出片中 / 已完成 / 失败）。

        和 save_timeline 分开是有意的：出片中改状态不该动版本号，
        更不该跟编辑器抢那把乐观锁 —— 抢了的话编辑一次就白出片。
        """
        raise NotImplementedError

    def set_output(self, project_id: str, output: dict) -> ProjectRecord:
        """记下成片在哪（相对输出目录的文件名）。前端要按它去取片子。"""
        raise NotImplementedError

    def rename(self, project_id: str, title: str) -> ProjectRecord:
        """改工程标题。

        和 save_timeline 分开：改名字不动时间轴、也不动版本号（成片复用不受影响），
        只更新最后修改时间让它在列表里排到前面。
        """
        raise NotImplementedError

    def delete(self, project_id: str) -> None:
        raise NotImplementedError
