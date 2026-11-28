"""版本号守门：算法改了没升版本，就会复用旧烘焙帧/旧成片（审计 P1-1）。"""

from pathlib import Path

from server.api.export_support import RENDER_REVISION, render_key
from server.infra.render.effect_bake import EFFECT_REVISION
from server.infra.render.huazi import HUAZI_REVISION

REPO_ROOT = Path(__file__).resolve().parents[1]
FRONTEND = REPO_ROOT / "apps/web/src/lib/renderRevision.ts"


class TestRevisions:
    def test_整行特效版本是_fx6(self):
        assert EFFECT_REVISION == "fx6"

    def test_成片指纹带三个版本号(self):
        key = render_key(False, "")
        assert f"fx={EFFECT_REVISION}" in key
        assert f"huazi={HUAZI_REVISION}" in key
        assert f"rev={RENDER_REVISION}" in key

    def test_前端版本号和后端一致(self):
        text = FRONTEND.read_text(encoding="utf-8")
        assert f"RENDER_REVISION = '{RENDER_REVISION}'" in text
