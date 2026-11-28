# 字体目录

## 本仓库包含

| 文件 | 用途 | 授权 |
| --- | --- | --- |
| `SourceHanSansCN-Heavy.otf` | 默认「特黑体」 | Apache 2.0 |
| `_思源黑体SourceHanSansCN-Bold.otf` | 「思源黑体」 | Apache 2.0 |
| `OPPOSANS-*.TTF` | OPPO Sans 五档 | 按 OPPO 自身授权；对外分发前确认 |

## 不包含

字由（HelloFont）商用字体**不随仓库分发**。需要时把字体文件放到
`assets/fonts/HelloFont/`，仅供本机/已授权环境使用：

```
assets/fonts/HelloFont/HelloFont ID YouQiTi.ttf
assets/fonts/HelloFont/HelloFont ID HeiTang.ttf
...
```

代码仍保留字由字体的名字映射，老工程/老时间轴里存了这些字体名时可以解析；
文件不存在时不会因为缺字体导致服务起不来。

## 怎么用

代码里填好认的名字，登记表负责翻成 libass 内部名：

```python
SubtitleStyle(font="特黑体")        # → Source Han Sans CN Heavy
SubtitleStyle(font="思源黑体")      # → Source Han Sans CN Bold
```

字体文件由 `infra/render/fonts.py` 递归扫描、平铺到渲染工作目录后交给 libass。
