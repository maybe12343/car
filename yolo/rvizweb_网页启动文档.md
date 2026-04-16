# rvizweb 网页启动文档

适用环境：

- Ubuntu 20.04
- ROS Noetic
- 已经编译好 `rvizweb`
- 需要在网页端查看 ROS 中的点云 / TF / Marker / 地图等数据

---

## 1. 先明确 rvizweb 依赖什么

`rvizweb` 本质上不是单独一个网页就能显示数据，它通常依赖下面几部分同时工作：

1. **ROS 主站**
   - `roscore`

2. **你的数据发布节点**
   - 例如雷达点云、TF、map、odom、marker 等

3. **WebSocket 桥接**
   - 一般是 `rosbridge_server`
   - 作用：让网页能通过 websocket 读取 ROS 话题

4. **静态网页服务**
   - 把 `rvizweb/build/www` 目录作为网页目录启动一个 http 服务

---

## 2. 启动前检查

先打开一个终端，加载 ROS 环境：

```bash
source /opt/ros/noetic/setup.bash
source ~/shep_wk/devel/setup.bash
```

如果你的工作空间不是 `~/shep_wk`，就改成你自己的路径。

检查 `rvizweb` 包是否存在：

```bash
rospack find rvizweb
```

如果能输出类似：

```bash
/home/ubuntu/shep_wk/src/rvizweb
```

说明包存在。

---

## 3. 标准启动顺序

建议严格按照下面顺序启动。

---

### 第一步：启动 roscore

终端1：

```bash
source /opt/ros/noetic/setup.bash
source ~/shep_wk/devel/setup.bash
roscore
```

---

### 第二步：启动你的 ROS 数据源

终端2：

按你的实际项目启动，比如雷达 + mapping：

```bash
source /opt/ros/noetic/setup.bash
source ~/shep_wk/devel/setup.bash
roslaunch unitree_lidar_ros run_without_rviz.launch
```

终端3：

```bash
source /opt/ros/noetic/setup.bash
source ~/shep_wk/devel/setup.bash
roslaunch point_lio_unilidar mapping_unilidar_l2.launch
```

你也可以换成你自己的其他启动命令，关键是要保证网页想显示的话题真的已经在 ROS 里发布了。

例如检查：

```bash
rostopic list
```

常见要有的数据：

```bash
/unilidar/cloud
/tf
/tf_static
/map
/odom
```

查看某个话题是否真的有数据：

```bash
rostopic echo -n 1 /unilidar/cloud
```

---

### 第三步：启动 rosbridge_websocket

终端4：

```bash
source /opt/ros/noetic/setup.bash
source ~/shep_wk/devel/setup.bash
roslaunch rosbridge_server rosbridge_websocket.launch
```

启动成功后，默认 websocket 地址一般是：

```text
ws://<你的主机IP>:9090
```

例如：

```text
ws://192.168.50.140:9090
```

可以检查 9090 端口是否启动：

```bash
ss -lntp | grep 9090
```

---

### 第四步：启动 rvizweb 网页静态服务

终端5：

先进入网页目录：

```bash
cd ~/shep_wk/src/rvizweb/build/www
```

然后启动 HTTP 服务：

```bash
python3 -m http.server 8010
```

启动后网页地址通常是：

```text
http://<你的主机IP>:8010
```

例如：

```text
http://192.168.50.140:8010
```

---

## 4. 最小可用启动命令汇总

如果你现在只想快速启动，直接按这个顺序执行。

---

### 终端1

```bash
source /opt/ros/noetic/setup.bash
source ~/shep_wk/devel/setup.bash
roscore
```

### 终端2

```bash
source /opt/ros/noetic/setup.bash
source ~/shep_wk/devel/setup.bash
roslaunch unitree_lidar_ros run_without_rviz.launch
```

### 终端3

```bash
source /opt/ros/noetic/setup.bash
source ~/shep_wk/devel/setup.bash
roslaunch point_lio_unilidar mapping_unilidar_l2.launch
```

### 终端4

```bash
source /opt/ros/noetic/setup.bash
source ~/shep_wk/devel/setup.bash
roslaunch rosbridge_server rosbridge_websocket.launch
```

### 终端5

```bash
cd ~/shep_wk/src/rvizweb/build/www
python3 -m http.server 8010
```

---

## 5. 浏览器访问方法

在同一局域网电脑浏览器输入：

```text
http://192.168.50.140:8010
```

把 `192.168.50.140` 改成运行 rvizweb 的那台 Ubuntu / Jetson 的实际 IP。

查看本机 IP：

```bash
ip a
```

或者：

```bash
hostname -I
```

---

## 6. 页面打开后还是没画面的排查顺序

rvizweb 页面能打开，不代表一定能显示 ROS 数据。  
建议按下面顺序排查。

---

### 6.1 先确认网页能访问

本机测试：

```bash
curl http://127.0.0.1:8010
```

局域网其他电脑访问：

```text
http://你的IP:8010
```

如果打不开，优先检查：

- `python3 -m http.server 8010` 是否还在运行
- 是否进入了正确目录 `~/shep_wk/src/rvizweb/build/www`
- 防火墙是否拦截
- IP 是否写错

---

### 6.2 确认 rosbridge 正常

检查 9090 端口：

```bash
ss -lntp | grep 9090
```

如果没有，重新启动：

```bash
roslaunch rosbridge_server rosbridge_websocket.launch
```

---

### 6.3 确认 ROS 话题本身有数据

例如：

```bash
rostopic hz /unilidar/cloud
rostopic echo -n 1 /tf
rostopic echo -n 1 /map
```

如果 ROS 自己都没数据，网页肯定也显示不出来。

---

### 6.4 确认 frame_id 和 TF 正常

rvizweb 和本地 rviz 一样，显示依赖 TF。

检查点云的 frame_id：

```bash
rostopic echo -n 1 /unilidar/cloud/header
```

看是否类似：

```text
frame_id: "unilidar_lidar"
```

再检查 TF 树里是否存在这个坐标系：

```bash
rosrun tf tf_echo map unilidar_lidar
```

或者：

```bash
rosrun tf view_frames
```

如果没有 TF 关系，网页里通常会出现：

- Fixed Frame 不存在
- PointCloud 不显示
- 地图和点云漂移
- 什么都没有

---

### 6.5 确认 Fixed Frame 设置对了

页面里 Fixed Frame 一般要设置成你的系统真实存在的坐标系，例如：

- `map`
- `odom`
- `unilidar_lidar`

不要随便填一个不存在的 frame。

如果你的系统暂时没有完整 TF，测试时可以先把 Fixed Frame 设成点云自己的 frame，例如：

```text
unilidar_lidar
```

---

## 7. 你之前常见报错的直接处理

---

### 问题1：`python3 -m http.server 8010` 报 FileNotFoundError

这是因为你当前所在目录不存在，或者终端记住了一个已经失效的目录。

处理方法：

```bash
cd ~
cd ~/shep_wk/src/rvizweb/build/www
python3 -m http.server 8010
```

也可以直接指定目录：

```bash
python3 -m http.server 8010 --directory ~/shep_wk/src/rvizweb/build/www
```

---

### 问题2：网页能打开但没有任何画面

按这个顺序查：

1. `roscore` 是否启动
2. `rosbridge_websocket` 是否启动
3. 点云/TF/map 话题是否真的有数据
4. 页面里 Fixed Frame 是否设置正确
5. 话题名字是否填对
6. frame_id 是否存在于 TF 树中

---

### 问题3：本机能访问，其他电脑访问不了

检查：

```bash
hostname -I
ss -lntp | grep 8010
ss -lntp | grep 9090
```

确认：

- 网页服务监听正常
- rosbridge 监听正常
- 两台设备在同一网段
- 对方能 ping 通这台主机

测试：

```bash
ping 192.168.50.140
```

---

### 问题4：本地 rviz 有画面，网页没有

这通常说明：

- ROS 数据没问题
- 问题出在网页层或者 TF / fixed frame / rosbridge

优先检查：

```bash
rostopic list
rostopic echo -n 1 /tf
rostopic echo -n 1 /unilidar/cloud/header
rosrun tf tf_echo map unilidar_lidar
```

---

## 8. 推荐的启动别名（可选）

如果你嫌每次输入太麻烦，可以写到 `~/.bashrc`：

```bash
alias cw='cd ~/shep_wk'
alias srcnoetic='source /opt/ros/noetic/setup.bash && source ~/shep_wk/devel/setup.bash'
alias rvizweb_www='cd ~/shep_wk/src/rvizweb/build/www && python3 -m http.server 8010'
alias rvizweb_ws='source /opt/ros/noetic/setup.bash && source ~/shep_wk/devel/setup.bash && roslaunch rosbridge_server rosbridge_websocket.launch'
```

生效：

```bash
source ~/.bashrc
```

以后直接执行：

```bash
rvizweb_ws
rvizweb_www
```

---

## 9. 一套最实用的最终启动流程

你现在实际使用时，建议照这个来：

### 终端1
```bash
source /opt/ros/noetic/setup.bash
source ~/shep_wk/devel/setup.bash
roscore
```

### 终端2
```bash
source /opt/ros/noetic/setup.bash
source ~/shep_wk/devel/setup.bash
roslaunch unitree_lidar_ros run_without_rviz.launch
```

### 终端3
```bash
source /opt/ros/noetic/setup.bash
source ~/shep_wk/devel/setup.bash
roslaunch point_lio_unilidar mapping_unilidar_l2.launch
```

### 终端4
```bash
source /opt/ros/noetic/setup.bash
source ~/shep_wk/devel/setup.bash
roslaunch rosbridge_server rosbridge_websocket.launch
```

### 终端5
```bash
cd ~/shep_wk/src/rvizweb/build/www
python3 -m http.server 8010
```

### 浏览器访问
```text
http://你的IP:8010
```

---

## 10. 结论

rvizweb 网页正常显示，必须同时满足这 4 个条件：

1. ROS 主站正常
2. 你的传感器 / mapping 数据正常发布
3. rosbridge 正常启动
4. 网页静态服务正常启动

只要缺其中一个，页面就容易出现：

- 能打开网页但没数据
- 连不上 ROS
- 看不到点云
- Fixed Frame 报错

