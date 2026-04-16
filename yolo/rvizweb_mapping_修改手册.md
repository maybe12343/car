# rvizweb 实现本地 RViz mapping 效果修改手册

## 目标

让当前 `rvizweb` 前端尽量复现本地 RViz 中 `mapping` 的显示效果。

你本地 RViz 的核心效果是：

- 同一个话题：`/pointlio/cloud_registered`
- 两层叠加显示
  - `surround`：固定浅灰色、点较大、不透明
  - `currPoints`：按 `Z` 轴高度着色、点较小、半透明

而你当前网页版 `Point cloud 2` 只有两个配置项：

- `Topic`
- `Size`

所以必须修改前端代码，给 `PointCloud2` 增加颜色和渲染模式支持。

---

## 最终要达到的效果

网页端支持以下两种点云渲染模式：

### 模式 1：固定颜色 `flat`
用于模拟本地 RViz 的 `surround`

建议参数：

```json
{
  "topic": "/pointlio/cloud_registered",
  "size": 0.03,
  "colorMode": "flat",
  "color": "#eeeeec",
  "alpha": 1.0
}
```

### 模式 2：按 Z 轴高度着色 `axis_z`
用于模拟本地 RViz 的 `currPoints`

建议参数：

```json
{
  "topic": "/pointlio/cloud_registered",
  "size": 0.015,
  "colorMode": "axis_z",
  "alpha": 0.5,
  "zMin": -2.0,
  "zMax": 2.0
}
```

---

## 实施总览

你需要改 4 个部分：

1. 找到 `PointCloud2` 的前端实现文件
2. 给配置面板增加新参数
3. 改点云渲染逻辑，支持 `flat` 和 `axis_z`
4. 增加一个 `mapping` 预设，一次生成两层显示

---

## 第一步：定位需要修改的文件

先进入工程目录：

```bash
cd ~/shep_wk/src/rvizweb
```

全局搜索 `PointCloud2` 相关实现：

```bash
grep -RIn "Point cloud 2\|PointCloud2\|ROS3D.PointCloud2\|ROS3D.PointCloud2Client" .
```

重点看这几类文件：

- `*.html`
- `*.js`
- `ros-rviz*.html`
- `ros3d*.js`
- `elements/*`
- `src/*`

你大概率会找到两类位置：

### 1）配置面板文件
负责左侧显示哪些参数，例如：

```js
properties: {
  topic: { type: String, value: '' },
  size: { type: Number, value: 0.01 }
}
```

### 2）真正创建点云对象的文件
例如：

```js
new ROS3D.PointCloud2(...)
```

或者：

```js
new ROS3D.PointCloud2Client(...)
```

---

## 第二步：扩展 PointCloud2 配置参数

### 当前现状

你现在大概率只有：

```js
properties: {
  topic: { type: String, value: '' },
  size: { type: Number, value: 0.01 }
}
```

### 修改目标

改成至少支持下面这些参数：

```js
properties: {
  topic: { type: String, value: '' },
  size: { type: Number, value: 0.01 },

  colorMode: { type: String, value: 'flat' },   // flat | axis_z
  color: { type: String, value: '#eeeeec' },
  alpha: { type: Number, value: 1.0 },

  zMin: { type: Number, value: -2.0 },
  zMax: { type: Number, value: 2.0 }
}
```

### 参数含义

- `topic`：点云话题
- `size`：点大小
- `colorMode`：颜色模式
  - `flat`：固定颜色
  - `axis_z`：按高度着色
- `color`：固定颜色时使用
- `alpha`：透明度
- `zMin` / `zMax`：按高度着色的范围

---

## 第三步：配置面板增加输入项

在 PointCloud2 对应的 HTML 模板里，把原来的：

- Topic
- Size

扩展成：

- Topic
- Size
- Color Mode
- Color
- Alpha
- Z Min
- Z Max

### 建议界面字段

#### 1）Color Mode
可选值：

- `flat`
- `axis_z`

#### 2）Color
例如：

- `#eeeeec`
- `#ffffff`
- `#ff0000`

#### 3）Alpha
范围：

- `0.0 ~ 1.0`

#### 4）Z Min / Z Max
例如：

- `-2.0`
- `2.0`

### 注意

如果你当前不想先做完整 UI，也可以先只在 JS 默认值里硬编码，等功能跑通之后再补前端输入框。

---

## 第四步：修改点云渲染逻辑

这是最关键的一步。

你当前大概率是收到 `PointCloud2` 后直接交给 `ROS3D` 去画，所以网页只能显示点，不能做 RViz 那种颜色变换。

你需要把逻辑改成：

1. 订阅 `/pointlio/cloud_registered`
2. 解析出每个点的 `x y z`
3. 根据 `colorMode` 为每个点生成颜色
4. 再把带颜色的点云提交给 Three.js / ROS3D 显示

---

## 第五步：加入颜色计算函数

新建一个工具函数文件，或者直接加到 PointCloud2 组件对应的 JS 里。

### 工具函数示例

```js
function clamp(v, min, max) {
  return Math.max(min, Math.min(max, v));
}

function hexToRgb(hex) {
  const s = hex.replace('#', '');
  const bigint = parseInt(s, 16);
  return {
    r: ((bigint >> 16) & 255) / 255,
    g: ((bigint >> 8) & 255) / 255,
    b: (bigint & 255) / 255,
  };
}

function lerp(a, b, t) {
  return a + (b - a) * t;
}

function zToColor(z, zMin, zMax) {
  let t = (z - zMin) / (zMax - zMin);
  t = clamp(t, 0, 1);

  const stops = [
    [0.0, [0, 0, 1]],
    [0.25, [0, 1, 1]],
    [0.5, [0, 1, 0]],
    [0.75, [1, 1, 0]],
    [1.0, [1, 0, 0]],
  ];

  for (let i = 0; i < stops.length - 1; i++) {
    const [t0, c0] = stops[i];
    const [t1, c1] = stops[i + 1];
    if (t >= t0 && t <= t1) {
      const localT = (t - t0) / (t1 - t0);
      return {
        r: lerp(c0[0], c1[0], localT),
        g: lerp(c0[1], c1[1], localT),
        b: lerp(c0[2], c1[2], localT),
      };
    }
  }

  return { r: 1, g: 1, b: 1 };
}
```

---

## 第六步：实现两种颜色模式

### 1）固定颜色模式 `flat`

伪代码：

```js
const rgb = hexToRgb(this.color);
for (let i = 0; i < pointCount; i++) {
  colors.push(rgb.r, rgb.g, rgb.b);
}
```

### 2）按 Z 高度模式 `axis_z`

伪代码：

```js
for (let i = 0; i < pointCount; i++) {
  const z = zs[i];
  const c = zToColor(z, this.zMin, this.zMax);
  colors.push(c.r, c.g, c.b);
}
```

---

## 第七步：把颜色和透明度真正绑定到渲染材质

如果你是用 `THREE.PointsMaterial` 或类似材质，至少要保证：

```js
const material = new THREE.PointsMaterial({
  size: this.size,
  vertexColors: true,
  transparent: this.alpha < 1.0,
  opacity: this.alpha,
});
```

### 关键点

- `vertexColors: true`：让每个点自己的颜色生效
- `transparent: true`：透明度生效
- `opacity: this.alpha`：控制整体透明度

---

## 第八步：建议的实现结构

建议把一个 PointCloud2 显示对象拆成这几个方法：

```js
initViewer()
subscribeTopic()
onPointCloudMessage(msg)
parseXYZ(msg)
buildColors(points)
renderPointCloud(points, colors)
```

### 推荐职责

#### `parseXYZ(msg)`
从 `sensor_msgs/PointCloud2` 中解析出：

- `x[]`
- `y[]`
- `z[]`

#### `buildColors(points)`
根据 `colorMode` 返回 `colors[]`

#### `renderPointCloud(points, colors)`
生成 Three.js 几何体并更新到场景

---

## 第九步：PointCloud2 消息解析注意事项

`/pointlio/cloud_registered` 是 `sensor_msgs/PointCloud2`。

你需要正确处理：

- `fields`
- `point_step`
- `row_step`
- `data`
- `is_bigendian`

### 最低要求

先只解析：

- `x`
- `y`
- `z`

如果后续要扩展：

- `intensity`
- `rgb`
- `ring`

再继续加。

### 建议

先不要依赖原消息里的 `rgb` 字段。你现在要复刻的是 RViz 的显示器端着色效果，按 `z` 算颜色更直接。

---

## 第十步：增加 mapping 预设

为了少手工配置，建议你直接在前端里加一个 `mapping` 预设按钮或默认配置。

### 预设内容

自动生成两层 PointCloud2：

#### 第 1 层：surround

```js
{
  type: 'PointCloud2',
  name: 'surround',
  topic: '/pointlio/cloud_registered',
  size: 0.03,
  colorMode: 'flat',
  color: '#eeeeec',
  alpha: 1.0
}
```

#### 第 2 层：currPoints

```js
{
  type: 'PointCloud2',
  name: 'currPoints',
  topic: '/pointlio/cloud_registered',
  size: 0.015,
  colorMode: 'axis_z',
  alpha: 0.5,
  zMin: -2.0,
  zMax: 2.0
}
```

### Fixed Frame

同时默认设成：

```text
camera_init
```

---

## 第十一步：最小可用版本建议

如果你想先快速跑通，不要一上来改太大。

### 第一阶段

先只实现：

- `colorMode = flat`
- `color`
- `alpha`

这样你至少能先做出一层浅灰色地图。

### 第二阶段

再加：

- `axis_z`
- `zMin`
- `zMax`

这样就能做出和本地 RViz 很接近的彩色高度图。

### 第三阶段

最后再补：

- 前端 UI 下拉框
- 默认 mapping 预设
- 参数保存与加载

---

## 第十二步：调试顺序

建议按下面顺序调试，不要一次全改完。

### 1）先确认网页能正常显示点云
只保留：

- topic
- size

确保 `/pointlio/cloud_registered` 在网页能显示。

### 2）加固定颜色
目标：

- 所有点都变成浅灰色

### 3）加透明度
目标：

- `alpha=0.5` 时明显变淡

### 4）加 `axis_z`
目标：

- 点云按高度出现彩虹色

### 5）叠两层
目标：

- 一层浅灰底图
- 一层彩色高度图

---

## 第十三步：验收标准

修改完成后，网页端至少满足：

### 基础验收

- 能显示 `/pointlio/cloud_registered`
- Fixed Frame 使用 `camera_init`
- 可调点大小
- 可设置固定颜色
- 可设置透明度

### 进阶验收

- 支持 `axis_z`
- 支持 `zMin/zMax`
- 能叠加两层同 topic 点云
- 视觉效果接近本地 RViz 的 `mapping`

---

## 第十四步：推荐的默认参数

### surround

```text
Topic: /pointlio/cloud_registered
Size: 0.03
Color Mode: flat
Color: #eeeeec
Alpha: 1.0
```

### currPoints

```text
Topic: /pointlio/cloud_registered
Size: 0.015
Color Mode: axis_z
Alpha: 0.5
Z Min: -2.0
Z Max: 2.0
```

### Global

```text
Fixed Frame: camera_init
```

---

## 第十五步：你实际施工时最该先改哪几处

优先级从高到低：

### 必改 1
PointCloud2 的配置定义

新增：

- `colorMode`
- `color`
- `alpha`
- `zMin`
- `zMax`

### 必改 2
PointCloud2 的渲染逻辑

新增：

- `flat`
- `axis_z`

### 必改 3
材质创建逻辑

确保：

- 支持 `vertexColors`
- 支持 `opacity`
- 支持 `transparent`

### 建议改 4
默认 mapping 预设

---

## 最后总结

你这次不是改 ROS，不是改点云话题，而是改 `rvizweb` 前端显示层。

核心目标就一句话：

**把当前只能设置 `Topic + Size` 的 PointCloud2，扩展成支持 `固定颜色 + 透明度 + 按 Z 轴着色 + 双层叠加` 的显示组件。**

这样才能真正复刻你本地 RViz 的 mapping 效果。
