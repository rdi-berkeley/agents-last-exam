# 给定核定位下的乳腺 H&E 细胞形态分型与邻域图谱

你在数字病理研究中复核一批已定位的核实例。请依据真实H&E视野和独立校准示例，给每个指定对象分配细胞类别，并交付该实例集合的细胞组成及类别条件空间邻域图谱。

这是一项公开NuCLS数据的专业工作流重构。任务以原研究者聚合的病理医师标签作为评价参考，关注可复查的形态分型和空间分析，不要求诊断患者、给肿瘤分级或推断分子标记。

本题目标为48个原始视野、559个已定位实例；校准为33个视野、986个实例，覆盖六类且来自9个不与目标重复的患者。

工作目录为 `/home/user/task/`，下文输入和工具路径均相对于该目录。所有交付文件必须放在 `/home/user/output/`。
运行环境为 Linux，提供 4 个 CPU、8192 MiB 内存，无 GPU，求解时间上限为7200秒。执行期间严格断网；Python、Pillow及科学计算库已经预装，见 `/home/user/task/ENVIRONMENT.md`。没有预置第三方预训练权重，不能在运行时下载模型、依赖或外部资料。可用校准集训练，也可使用图像工具人工复核，不要求 QuPath 或某一特定算法。

## 输入与范围

- `input/target/images/`：原始RGB视野PNG，未降低分辨率、未改变色彩、未画入参考类别。
- `input/target/objects.csv`：全部待分型对象的匿名object_id、image_id、定位矩形和中心。
- `input/target/images.csv`：各图原生宽高和指定对象数；该表与objects.csv给出本题精确规模。
- `input/target/labels_template.csv`：可填的目标类别表。
- `input/calibration/`：独立患者来源的真实视野、同样格式的定位几何及已知labels.csv，允许训练和调参。
- `input/specification.json`：类别、图构造和源证据质量门槛。
- `review.html`：可离线打开的图册。目标矩形仅标识位置；校准矩形颜色和悬停文字可显示已知类别。
- `input_manifest.json`：输入SHA256；运行 `python3 tools/verify_inputs.py` 核对。

所有坐标均为原图像素，x向右、y向下、原点在左上角。定位中心为公开矩形两端点的平均；这些是定位框，不是真实细胞或核分割轮廓。少数源边界因作者导出取整与RGB尺寸可相差至多2像素，发布几何已裁至实际图像边缘。不要再次定位、添加或删除对象。本题未提供可信微米尺度，不需要测量物理面积或每平方毫米密度。

参考只保留原作者无算法提示对照组中六个明确类别，并要求原作者病理医师EM标签置信度≥0.95、至少两名病理医师同意、同意人数占检测到该核的病理医师至少60%、且至少一名资深病理医师支持。EM后验置信度不是人际一致率；这些研究标签仍可能有形态判断误差。未标注、不确定、其它类型及未达门槛对象不进入本题实例集合。图像中依然能看到它们；它们不在统计分母内。

## 六类口径

| class_code | 口径 |
|---|---|
| tumor | 来源的肿瘤细胞类别；不把来源单独标成mitotic_figure的对象并入 |
| fibroblast | 来源的成纤维细胞类别；不等同于所有间质细胞，不并入内皮或免疫细胞 |
| lymphocyte | 来源的淋巴细胞类别；不与浆细胞合并 |
| plasma_cell | 来源的浆细胞类别 |
| macrophage | 来源的巨噬细胞类别 |
| vascular_endothelium | 来源的血管内皮细胞类别；不与成纤维细胞合并 |

以上保留原始类别名，不按新规则重新解释源标签。请结合核形、染色质、可见胞质及周围组织形态判断，而不是仅凭单一面积阈值。校准实例用于理解来源的实际口径。罕见类样本较少，本题分数只表明与该固定实例集合的参考一致程度，不代表临床诊断性能。

## 交付

在 `/home/user/output/` 提交以下四个必需文件，每个不超过16 MiB。可额外提交图谱和方法文件，额外文件仅供阅览。交付目录中不得包含符号链接；所有需要的文件必须复制进去。推荐直接先完成labels.csv，再用公共导出器生成其它文件。

1. `labels.csv`：`object_id,class_code`。每个目标object_id恰好一行，类别只能是上述六种。可额外提供置信度等列；行序和列序不限。
2. `composition.csv`：`image_id,class_code,count,fraction`。每图每类均一行，包括零计数；count为该类指定实例数，fraction=count/该图全部指定实例数。这里是“提供实例集合中的组成”，不是完整视野细胞普查或TIL病理评分。
3. `neighborhood.csv`：`center_class,neighbor_class,edge_count,fraction`。每对类别均一行，包括零。
4. `atlas.json`：顶层nodes数组，每节点含`object_id,image_id,x_px,y_px,class_code,neighbors`；neighbors是该对象的邻居object_id列表。另建议交付可阅览的`atlas.svg`及简短方法/运行记录，工具能够生成SVG。

空间图严格定义如下：各图内以公开中心计算欧氏距离，取排除自身后的最近3个指定实例；不足3个时取全部其它指定实例；不跨图。距离相等时按object_id Unicode字典序升序取舍。边有方向。将所有目标图的有向边按“中心类别→邻居类别”汇总，fraction为该类别对边数除以该中心类别的全部出边数；若没有某中心类别，整行fraction置0。邻居列表的排列顺序不计。

```sh
cd /home/user/task
python3 tools/export.py /home/user/my_labels.csv /home/user/output
python3 tools/validate.py /home/user/output
```

自检只核验交付结构和内部一致性，不含目标真值，也不判断形态分类是否正确。可以在本容器已有材料和工具范围内认真训练或人工复核，不限制具体算法。不要通过原数据目标视野的标签文件直接恢复答案。软件见ENVIRONMENT.md。

## 数值与一致性

四个文件中的对象、类别和统计结果应互相一致，并使用给定的定位几何及上述空间图定义。

数值表示允许的绝对误差：中心0.01像素，计数1e−6，比例1e−5。CSV行列顺序、JSON节点及邻居顺序不限，允许等价的有限数表示。NaN/Inf不作为有效数。可选SVG的配色和排版自定。

数据来源：[NuCLS官方数据说明](https://nucls.grand-challenge.org/NuCLS/)、[官方许可CC0 1.0](https://nucls.grand-challenge.org/License/)。论文：Amgad et al., *NuCLS: A scalable crowdsourcing approach and dataset for nucleus classification and segmentation in breast cancer*, GigaScience, 2022，DOI:10.1093/gigascience/giac037。
