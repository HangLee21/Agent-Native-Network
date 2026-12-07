import{n as e}from"./rolldown-runtime-XKyaHtl9.js";import{$ as t,B as n,C as r,F as i,J as a,K as o,O as s,W as c,at as l,ft as u,i as d,j as f,lt as p,s as m,ut as h,w as g}from"./i18n-DYPrO9ml.js";import{t as _}from"./_plugin-vue_export-helper-BDNMzG2s.js";var v=e({MANUAL_BODY:()=>b,MANUAL_TOC:()=>y}),y=[{id:`m-safety`,label:`1. 先读：安全须知`,sub:!1},{id:`m-ui`,label:`2. 实时监控页怎么看`,sub:!1},{id:`m-results`,label:`指令结果的几种显示`,sub:!0},{id:`m-drone`,label:`3. 飞机`,sub:!1},{id:`m-drone-flow`,label:`常用流程`,sub:!0},{id:`m-drone-prep`,label:`准备的 3 件事`,sub:!0},{id:`m-drone-link`,label:`遥控器接入平台`,sub:!0},{id:`m-drone-known`,label:`外场已经确定的事`,sub:!0},{id:`m-drone-field`,label:`还要测的项`,sub:!0},{id:`m-s10`,label:`4. S10（山猫 S10）`,sub:!1},{id:`m-s10-new`,label:`S10 新固件`,sub:!0},{id:`m-s10-walk`,label:`站起来、走动`,sub:!0},{id:`m-s10-map`,label:`画地图、定位`,sub:!0},{id:`m-s10-nav`,label:`导航到一个点`,sub:!0},{id:`m-s10-arm`,label:`机械臂`,sub:!0},{id:`m-s10-grasp`,label:`视觉抓取、萝卜一键抓取`,sub:!0},{id:`m-lite3`,label:`5. Lite3（绝影 Lite3）`,sub:!1},{id:`m-lite3-nav`,label:`户外导航`,sub:!0},{id:`m-terms`,label:`6. 名词解释`,sub:!1},{id:`m-status`,label:`7. 常见状态和报错`,sub:!1},{id:`m-src`,label:`8. 资料出处`,sub:!1}],b=`<h1>使用说明 · 实时监控（飞机 + 机器狗）</h1>
<p class="lead">给第一次用的人看：每一步按什么、为什么、出了问题看什么。名词的含义查了云深处的官方手册和开发资料（第 8 节）；标着 <span class="tbd">待狗方确认</span> 的，是查完仍确认不了的。</p>

<h2 id="m-safety">1. 先读：安全须知</h2>
<div class="callout"><b>网络上的急停、软急停都不能代替实体遥控器。</b>飞手和狗旁边的人全程手里拿着遥控器。</div>
<ul>
<li><b>急停（飞机）、软急停（狗）</b>：在右栏最下面，每台设备一个。<b>长按 0.8 秒</b>才触发，按下时按钮里有进度条，松早了不会发。飞机急停后原地悬停，不停桨（11-04 外场实测，要"DRC 已连接"）；S10 软急停后关节不再出力，狗会软下来；Lite3 软急停后进入保护状态并自动趴下。两只狗之后都要重新站立。</li>
<li><b>停止（狗）</b>：单击就发，停掉狗正在做的那件事（走、导航、机械臂和抓取）。S10 的站立、趴下、换步态、地图操作、拍照和识别，狗方接口不能中途取消，只能等它结束；紧急时长按软急停。Lite3 的「停止」还会把别人的控制也解除。</li>
<li><b>平台一次只操作一台</b>：顶部高亮的标签就是正在操作的设备。右栏最下面每台的按钮随时可按，按了不会切换设备。</li>
<li><b>按住移动不经过避障</b>：狗会照你按的方向直接走，要看着画面走；深度图只是用来看的。</li>
<li><b>"多久前"变黄、变灰</b>，说明画面或数据不是实时的，不要按它做判断。</li>
<li><b>开始前</b>：狗旁边有人、手里拿着实体遥控器；Lite3 电量官方建议至少 75%；画面的“多久前”是绿的。<b>用完</b>：S10 收回机械臂、趴下；Lite3 趴下、释放控制。</li>
<li><b>遇到危险</b>：飞机——飞手在遥控器上抢夺控制权 → 平台「返航」→ 平台长按「急停」。狗——松开方向键 → 「停止」→ 长按「软急停」→ 狗旁的人用实体遥控器。</li>
</ul>

<h2 id="m-ui">2. 实时监控页怎么看</h2>
<ul>
<li><b>顶部标签</b>：每台设备一个（A、B 是飞机，S10、Lite3 是狗）。绿点在线；灰色"离线"；红色"失联"（在做事时断了，要紧）；点在闪 = 平台正在让它动。点标签 = 换成操作这台。</li>
<li><b>主画面</b>：正在操作那台的画面。左上角写着画面是谁的、多久前收到的。</li>
<li><b>左下小窗</b>：其他在线设备的画面（地图、飞机视频、狗的相机）。点一格，它会放到主画面看，但<b>不会换操作的设备</b>，上方会写"当前操作 S10"。</li>
<li><b>右栏上半部分</b>：正在操作那台的面板。狗的面板最上面是<b>阶段条</b>（走到哪一步了）和<b>下一步</b>（现在该按什么、为什么有的按钮是灰的）。按钮按使用顺序编了号 ①②③。</li>
<li><b>右栏最下面</b>：所有设备的保命按钮。离线的设备收成一行"离线：…"，点它能看最后的数据。</li>
<li><b>按住移动</b>（操作狗时，主画面右下角）：按住方向键才动，松手、切到别的程序或设备都会立刻停。键盘：W/S 前后、A/D 平移、Q/E 或 ←/→ 转向（和飞机杆量模式相同），空格松开，Esc 停止。空格不是软急停。</li>
<li>名词旁边的 <button class="qm" tabindex="-1">?</button> 会跳到本说明对应的解释。</li>
</ul>
<h3 id="m-results">指令结果的几种显示</h3>
<table class="t"><tr><th>显示</th><th>意思</th></tr>
<tr><td>已发送，等狗回复…</td><td>指令发出去了，对方还没回。</td></tr>
<tr><td>狗已受理，执行中 N 秒</td><td>S10 正在做，会显示狗给的进度。</td></tr>
<tr><td>狗报告完成 / 设备已确认</td><td>做完了，并且对方说成功。</td></tr>
<tr><td>狗报告未完成：原因</td><td>做完了但没达到要求（例如误差太大）。<b>"完成"不等于"成功"</b>。</td></tr>
<tr><td>狗已收到</td><td>Lite3 只会回"收到了"，做没做到要看画面和状态。</td></tr>
<tr><td>导航已开始</td><td>S10 开始自己走了，到没到看导航状态。</td></tr>
<tr><td>失败：原因 / 超时</td><td>没做或没回。平台不会自动重试，由你决定要不要再按。</td></tr>
</table>

<h2 id="m-drone">3. 飞机</h2>
<h3 id="m-drone-flow">常用流程</h3>
<div class="flowd"><b>飞手接入</b><i>→</i><b>申请控制权</b><i>→</i><b>一键起飞</b><i>→</i><b>任务：飞往 / 环绕 / 航线 / 目标</b><i>→</i><b>返航</b></div>
<ol>
<li>飞手在遥控器 Pilot 2 的「云服务 → 开放平台」接入平台（3.2）；顶部标签变绿。</li>
<li>右栏点「申请控制权」，飞手在遥控器上点同意；之后遥控器的摇杆、拨轮、返航键、急停键不起作用，飞手可以随时在 Pilot 2 里点「抢夺控制权」收回。</li>
<li>「一键起飞」，确认起飞高度和返航高度。</li>
<li>在任务条里选一个任务；随时可以按「停止 · 悬停」。</li>
<li>「返航」，或由飞手收回控制。</li>
</ol>
<p>第一次用、或去外场之前，按顺序看：<b>准备（3.1）→ 遥控器接入平台（3.2）→ 外场已经确定的事（3.3）→ 还要测的项（3.4）</b>。原来《外场测试 · 无人机负责人指南》里的内容都在这里，并按 10-30、11-04、11-05 三次外场的结果改过。灰色编号（如 1-P1、4-2）和平台负责人的外场清单一致，沟通时说编号就行。</p>

<h3 id="m-drone-prep">3.1 准备的 3 件事</h3>
<p><b>① 注册大疆开发者，拿到 3 项凭证</b> <span class="code">1-P1</span></p>
<p>需要：一个邮箱；信用卡或手机号，只用来验证身份（大疆官方说明不会扣费）。网站是英文的，「」里是网页上的按钮名。</p>
<ol>
<li>用电脑浏览器打开 https://developer.dji.com/user，会跳到「Log in to DJI」登录页。有大疆账号就直接登录；没有就点页面下方的「Create Your DJI Account」注册。</li>
<li>网站要求补充开发者信息、验证信用卡或手机号时，按提示完成。</li>
<li>进入开发者中心后，点左侧的「Apps」，再点右侧的「CREATE APP」。</li>
<li>App Type 选「Cloud API」；App Name 填「UAV Field Test」；分类选最接近的一项；描述写"无人机任务平台外场测试"；提交。</li>
<li>去邮箱找大疆发来的应用激活邮件，点里面的链接激活。没收到就看看垃圾邮件。</li>
<li>回到开发者中心 →「Apps」→ 点开刚建的应用，能看到 App ID、App Key、App License。三项完整复制，发给平台负责人（License 很长，直接复制，不要手抄）。哪一步不清楚，截图发给平台负责人。</li>
</ol>
<p><b>② 准备飞机和遥控器</b> <span class="code">1-P2</span></p>
<ul>
<li>飞机电池、遥控器充满电。</li>
<li>带上螺旋桨，最好带一副备用。</li>
<li>拍下版本号：飞机固件、遥控器固件、Pilot 2 的版本。找不到也没关系，接入平台后平台能读到飞机的固件版本。</li>
</ul>
<p><b>③ 确定外场怎么上网</b> <span class="code">1-P3</span></p>
<ul>
<li>遥控器在外场要能上互联网：连能上网的 Wi-Fi，或者连手机开的热点。</li>
<li>用手机热点时确认流量够：开实时视频大约每小时 0.5–1.5 GB（按大疆标称的视频码率估算）。</li>
<li>方便时先在遥控器上试一下，确认能连上这个 Wi-Fi 或热点。</li>
<li>遥控器不需要和服务器、平台负责人的电脑在同一个网络里。</li>
<li><b>两台遥控器各用各的网络</b>（各自的 4G 卡或各自的热点）：11-04、11-05 两次外场，两台走同一个网络出口，网络一断两台一起掉线。</li>
</ul>
<p>3 件事做完，发给平台负责人：App ID、App Key、App License；版本号的照片（找得到的话）；一句话说明外场用什么网络。</p>

<h3 id="m-drone-link">3.2 遥控器接入平台</h3>
<p>前提：遥控器能上网。飞机可以不开机；开机的话<b>必须卸桨</b>。</p>
<div class="callout info"><b>接入页地址</b>（在 Pilot 2 里输入）：http://47.93.112.183:8081/pilot/index.html（外场服务器）。端口是 8081，不是 8080；后面的 /pilot/index.html 不能少。<br><b>平台访问码</b>：向平台负责人要。共 32 位，只有数字 0–9 和小写字母 a–f。</div>
<p><b>接入步骤</b> <span class="code">3-P1</span></p>
<ol>
<li>遥控器连上能上网的 Wi-Fi 或热点。</li>
<li>打开 Pilot 2，在主页面点「云服务」。</li>
<li>点右下角的「开放平台」。</li>
<li>输入上面的接入页地址，点右上角的「连接」。</li>
<li>在接入页（标题写着"无人机任务平台 · DJI Pilot 2 接入"）的「平台访问码」框里输入访问码，保持勾选「在本遥控器上记住访问码」，点「接入平台」。</li>
<li>页面一行一行显示结果：✓ 是成功，✗ 是失败。拍一张照片发给平台负责人。</li>
</ol>
<p><b>记住访问码</b>：记住以后，下次进入接入页会显示"已记住访问码，正在自动接入…"，不用再输。访问码改过时页面会提示"记住的访问码已失效，请重新输入"。不想让这台遥控器记住，点「忘记访问码」。</p>
<p>页面上依次出现：平台登录成功 → License 校验 → 遥控器 SN → 飞行器 SN → 设置工作空间 → 设置平台信息 → 加载 API 模块 → 加载设备上云模块 → 加载航线库模块 → 加载直播模块 → 设备上云（MQTT）连接成功。平台开了态势感知（另一架飞机显示在 Pilot 2 地图上）时，后面还有"加载 WS 模块""加载态势感知模块"两行。</p>
<ul>
<li><b>遥控器 SN</b>：第一次接入的遥控器写"首次接入"，平台自动登记；平台负责人在设置页「设备」里启用以后，平台才能操作它 <span class="code">3-P2</span>。以后接入写"平台设备 A，已启用"这样的字样；写"尚未启用"时找平台负责人。</li>
<li><b>License 校验要是 ✓</b>。✗ 多半是 3.1 的 3 项凭证复制错了：在开发者中心重新复制 App Key 发给平台负责人（这类 Key 通常 32 位，少一个字符就会失败）。</li>
<li><b>飞行器 SN</b>：飞机开机时显示出来；没开机写"未连接飞行器"。</li>
</ul>
<p><b>接入成功以后</b></p>
<ul>
<li>按遥控器的返回键回到 Pilot 2 主页面，主页面上显示工作空间「UAV 外场测试」。</li>
<li>只要不点退出，遥控器就一直在线，持续把数据发给平台。</li>
<li>要断开：再进入「云服务 → 开放平台」，点右上角的退出按钮。</li>
<li>平台重启（例如平台更新）以后，重新进入接入页登录一次，不然平台开不了视频。</li>
<li>视频开着时尽量不要重新进入接入页。</li>
</ul>
<p><b>接入失败怎么办</b>：把显示 ✗ 的那一行拍照发给平台负责人。常见原因：</p>
<ul>
<li>地址输错：端口是 8081，不是 8080；后面的 /pilot/index.html 不能少。</li>
<li>遥控器没有连上互联网。</li>
<li>访问码输错。</li>
<li>"设备上云（MQTT）"那一行：显示"… 连接断开，正在重新连接"是正常的（重新进入接入页时 Pilot 2 会先断开再马上连上），几秒内会变成"✓ 已重新连接"。10 秒还没连上会变成红色 ✗：从最近任务里把 Pilot 2 划掉，重新打开，再进入接入页；还不行就重启遥控器（11-04 遇到过一次，重开 Pilot 2 后就连上了）。</li>
</ul>
<p><b>航线同步检查</b> <span class="code">3-★1</span>：平台负责人在平台上点「同步到遥控器」后，飞手在 Pilot 2 的航线库里找到这条航线（名字平台负责人会告诉你），下载并打开，核对航点数量、高度、航点动作是否和平台负责人说的一致，把结果告诉平台负责人。</p>

<h3 id="m-drone-known">3.3 外场已经确定的事</h3>
<p>下面是外场实测过的结论，平台已经按这些设好；括号里是哪次外场。原来清单里的 4-1 控制权、4-3 和 5-4 急停、4-7 遥控器断网、4-8 平台重启、5-1 一键起飞、5-2 飞往、5-3 返航、6-1 逐点飞行、6-2 途中更新都已经测过，结论在这张表里。</p>
<table class="t"><tr><th style="width:110px">什么</th><th>实测结果</th><th style="width:30%">所以这样做</th></tr><tr><td><b>高度怎么填</b></td><td>平台上填的高度都是<b>相对起飞点</b>。一键起飞的目标高度、飞往的目标点，平台换算成椭球高发给飞机；安全起飞高度、返航高度，飞机按相对起飞点理解（10-30、11-04）。</td><td>设置页「参考系未明确的高度参数」用<b>按推断参考系校验</b>（默认值）。选「双重校验」时起飞会先冲高再降回（10-30 先冲到约 59 m 再降回 25 m），两架的返航高度也错不开。</td></tr><tr><td><b>激光测距的高度</b></td><td>激光测到的目标高度是<b>椭球高</b>（10-30：悬停 20 m 测正下方草地，激光给的高度 348.7 m，加 20 m 正好是飞机的椭球高 369 m）。</td><td>设置页「激光高度参考系」用<b>椭球高</b>（默认值）。</td></tr><tr><td><b>控制权</b></td><td>申请后遥控器弹出授权请求，飞手同意后几秒内平台显示"控制权 · DRC"；之后遥控器的摇杆、拨轮、返航键、急停键不起作用。</td><td>授权弹窗、「抢夺控制权」按钮在屏幕上的位置还没记下来（4-2）。</td></tr><tr><td><b>一键起飞</b></td><td>飞机原地垂直爬到填的高度后悬停（11-04 填 20 m，停在 20.0 m）。安全起飞高度最低 20 m（大疆规定），所以平台起飞至少到 20 m。</td><td>要更低，由飞手手动起飞。</td></tr><tr><td><b>急停</b></td><td>飞机停下、原地悬停，<b>不停桨</b>；正在做的返航也被打断（11-04：返航途中在 25 m 长按急停，飞机悬停在 25 m）。</td><td>急停要"DRC 已连接"。急停之后要继续，重新下指令（例如返航）。</td></tr><tr><td><b>返航</b></td><td>飞行器自己上报返航高度（相对起飞点，平台发 20 m 报 20 m），平台显示在飞行器信息里，飞手在 Pilot 2 里改了平台也能看到（11-04）。离起飞点只有几米时，飞机按当前高度直接返航，不爬升（10-30）。</td><td>两架同时飞：返航高度至少差 10 m，都不低于本次航线的最高航点（相等可以）。</td></tr><tr><td><b>避障和树</b></td><td>平台控制时飞机自己的避障照常工作：附近有高树时它会自己抬高（11-04 设 20 m，飞往和返航时实际升到 25–29 m）。B 机起降时多次报"障碍物接近"，航点之间也会短暂自动绕障（11-05）。</td><td>航线和汇合点避开高树，或者整体抬高，树冠上方再留约 10 m。两架靠高度差错开时尤其要留意：一架被树抬高，高度差就变小了。</td></tr><tr><td><b>飞往</b></td><td>目标比当前低时，飞机先平飞、快到点才下降。飞往途中飞机一直把相机对准要去的那个点：比目标高时会慢慢往下看，越近越低；这时平台按「向下」，1–2 秒就被飞机转回去（11-04、11-05）。</td><td>要控制云台，等到点悬停后再操作。飞得和目标点一样高，相机就不会往下压。</td></tr><tr><td><b>航线</b></td><td>「逐点飞行」每个点都到设定高度、短暂悬停再飞下一点。「途中更新」接近航点就转向下一点，不停，经过航点时可能还没到设定高度（11-04：设 20 m，经过航点 1 时在 22 m）。航点勾选"到达后悬停，等我确认再飞下一点"可以用：到点悬停，点「确认，继续航线」后继续（11-05，两台各飞 8 个航点）。</td><td>每个点都要准确到高度时用逐点飞行。</td></tr><tr><td><b>视频</b></td><td>两台的视频可以同时看。第一次打开会自动重试；一直显示"正在连接视频"时，点画面上或视频菜单里的「重新开启视频」（11-05）。</td><td>视频开着时尽量不要让飞手重新进入接入页（11-05 有一台推流停掉的时间，正好是重新进入接入页的时候）。</td></tr><tr><td><b>激光测距选目标</b></td><td>在视频上点选目标后测距，飞机悬停时 25–50 m 都测得到；飞机在动时会提示"激光读数不稳定"（11-05）。</td><td>悬停后再点选。</td></tr><tr><td><b>环绕</b></td><td>目标离飞机水平不到 10 m 时平台不发（目标在正下方时就是这样）。11-05 第一次把环绕发到真机，被飞机拒绝（错误码 325001），原因还在查。</td><td>现在先不要靠环绕。</td></tr><tr><td><b>飞到目标上方</b></td><td>能飞到；到了以后平台自动发的"看向目标"被飞机拒绝（错误码 327019，目标在正下方），不影响飞行（11-05）。</td><td>—</td></tr><tr><td><b>网络</b></td><td>两台遥控器走同一个网络出口时会一起掉线（11-04、11-05 各一次；11-05 那次十几秒后两台自动重连）。网络卡的时候，平台上的位置可能比实际晚十几秒（11-04 A 机晚了 15–20 秒）。</td><td>两台各用各的网络。网络卡时以飞手目视为准。</td></tr><tr><td><b>平台重启以后</b></td><td>平台重启（例如更新平台）以后，遥控器要在接入页重新登录一次，平台才能重新开启视频，否则会提示遥控器没上报可用的直播码流（11-05）。</td><td>平台负责人更新平台后，告诉飞手重新进入接入页。</td></tr></table>

<h3 id="m-drone-field">3.4 外场测试：还要测的项（平台负责人和飞手一起）</h3>
<div class="callout"><b>安全规则（每一步都适用）</b>
<ul>
<li>两人全程保持通话（对讲机或电话）。</li>
<li>平台负责人每发一个指令前先说出来，飞手说"可以"之后才发。</li>
<li>飞手说"接管"，平台负责人立即停止一切操作。</li>
<li>飞手对飞行安全有最终决定权。</li>
</ul></div>
<p><b>控制权：提前了解</b></p>
<ul>
<li>平台要控制飞机时，遥控器上会弹出授权请求，飞手点同意后平台才能控制。</li>
<li>平台控制期间，遥控器的摇杆、拨轮、返航键、急停键都不起作用。</li>
<li>收回控制：飞手在 Pilot 2 里点「抢夺控制权」；平台负责人也可以在右栏顶部「…」菜单里点「释放控制权」，把控制交还给飞手。</li>
<li>遇到危险按这个顺序：① 飞手抢夺控制权 → ② 平台「返航」→ ③ 平台长按「急停」（飞机原地悬停，要"DRC 已连接"）。</li>
</ul>
<p><b>每次起飞前，飞手确认</b>：场地开阔，下方和周围无人；离高树足够远，或者飞行高度在树冠上方留了余量；电池电量充足（平台默认要求不低于 25%）；遥控器网络信号稳定；知道「抢夺控制权」在哪里，全程手握遥控器。</p>
<p><b>到场后先做</b></p>
<ul>
<li>平台负责人先花几分钟调整网络设置（外场的公网地址和办公室不同），这段时间飞手开机、检查飞机。</li>
<li>飞手确认遥控器已接入平台：Pilot 2 主页面显示工作空间「UAV 外场测试」；没有的话按 3.2 重新接入。</li>
<li>平台负责人确认平台显示"已连接"，能看到飞机和遥控器的位置。</li>
<li>平台更新过或数据库重置过时，平台负责人看一眼设置页：「参考系未明确的高度参数」是按推断参考系校验，「激光高度参考系」是椭球高，两台设备都已启用，名称 A / B 和实物上贴的标签一致。</li>
<li>两架同时飞时，两个飞手互相核对 Pilot 2 里的返航高度和返航模式（应为"设定高度"）：至少差 10 m，都不低于本次航线的最高航点。</li>
</ul>
<h4>地面 · 飞机开机，卸桨</h4>
<table class="t"><tr><th style="width:46px">编号</th><th style="width:130px">测什么</th><th>怎么做</th><th style="width:32%">应该看到 · 要记下</th></tr><tr><td>4-2</td><td><b>抢夺控制权</b></td><td>平台负责人「申请控制权」，飞手同意；然后飞手在 Pilot 2 里找到「抢夺控制权」，点一下。</td><td>平台显示"失去控制权"，遥控器按键恢复正常。记下授权弹窗和「抢夺控制权」按钮在屏幕哪里，从点击到平台出现提示大约几秒。</td></tr><tr><td>4-4</td><td><b>飞机限高</b></td><td>平台负责人在右栏顶部「…」菜单（或「起飞前」卡片）里把「飞行器限高」改为 30 并确认；飞手在 Pilot 2 里看最大飞行高度。</td><td>平台显示设置成功；Pilot 2 里的限高变成 30 m。记下有没有变。</td></tr><tr><td>4-5</td><td><b>视频延迟</b></td><td>视频开着时，飞手在相机前放一部显示秒表的手机。</td><td>平台负责人记下画面比秒表慢多少。</td></tr><tr><td>4-6</td><td><b>指令回执用时</b></td><td>飞手不用操作；平台负责人在右栏「最近指令」的「全部」里看。</td><td>每条指令从发出到被飞机确认用了多久。</td></tr><tr><td>4-9</td><td><b>云台转速</b></td><td>平台负责人在主画面右侧相机工具条把转速选「快」，按住云台「上」或「下」2 秒；再选「慢」按住 2 秒。</td><td>「快」2 秒大约转 100°，「慢」大约 20°（看信息面板的"云台俯仰"）。记下实际转了多少。</td></tr></table>
<h4>低空 · 装桨，开阔无人场地，飞手全程手握遥控器</h4>
<table class="t"><tr><th style="width:46px">编号</th><th style="width:130px">测什么</th><th>怎么做</th><th style="width:32%">应该看到 · 要记下</th></tr><tr><td>5-5</td><td><b>紧急降落、强制降落</b></td><td>飞手手动起飞到低空悬停；平台负责人「申请控制权」，飞手同意，等"DRC 已连接"后，在保命区点「降落 ▾」→「解锁 30 秒」→「紧急降落」并确认。再测一次：飞手抢夺控制权、手动起飞悬停，平台负责人同样申请控制权后点「强制降落」。</td><td>飞机在当前位置降落到地面。记下两种降落各自的表现，有什么不同。</td></tr><tr><td>5-6</td><td><b>空中断链</b>（分两次）</td><td>平台负责人一键起飞，再用「飞往」让飞机飞向一个点。第一次：途中平台负责人在服务器上停掉平台；第二次：途中飞手关掉遥控器的网络。飞手观察，需要时抢夺控制权。</td><td>记下两次飞机各做了什么（继续飞、悬停、返航……）。每次测完恢复平台或网络。</td></tr><tr><td>5-9</td><td><b>比返航高度高时返航</b></td><td>离起飞点 50 m 以外、飞得比返航高度高时，平台负责人点「返航」并确认；再在离起飞点 20 m 以内试一次。</td><td>记下飞机是保持当前高度返航，还是先降到返航高度；离得近时是不是直接降落。</td></tr></table>
<h4>航线 · 2–3 个航点，短距离，低于限高</h4>
<table class="t"><tr><th style="width:46px">编号</th><th style="width:130px">测什么</th><th>怎么做</th><th style="width:32%">应该看到 · 要记下</th></tr><tr><td>6-3</td><td><b>用 Pilot 2 执行航线</b></td><td>平台负责人先「释放控制权」，再对这条航线点「同步到遥控器」；飞手在 Pilot 2 航线库里找到它，下载、打开，核对航点数量、高度、航点动作，然后自己在 Pilot 2 里执行。</td><td>飞机按航线飞，平台地图上能看到飞机的位置。记下 Pilot 2 能不能正常导入和执行，和平台执行有什么不同。航点的"等我确认"在这种方式下不起作用。</td></tr></table>
<p><b>继续的条件</b>：上一项结果正常，才做下一项；有意外就停下，查明原因。</p>
<p><b>全部测完后</b>：平台负责人「释放控制权」，遥控器恢复正常。两人一起把记下的结果整理给平台负责人，平台负责人把结论补进 3.3。</p>

<h2 id="m-s10">4. S10（云深处山猫 S10，带机械臂）</h2>
<p>S10 是云深处（DEEP Robotics）的轮足机器人：四条腿，腿的末端是轮子。狗方在上面装了一条六轴机械臂和腕部相机，并装了自己的建图导航程序。S10 一次只做一件事：正在执行一个动作时，别的动作狗会拒绝（停止类除外），所以那时其他按钮是灰的。</p>
<p>S10 的几种基本状态（官方 S10 开发资料）：<b>空闲</b> → <b>站立</b> → <b>RL 控制</b>（可以走）；站立或 RL 控制时可以<b>趴下</b>，趴下后可以再站立；任何时候进入<b>阻尼</b>后，3 秒后回到空闲，要重新站立。</p>
<h3 id="m-s10-new">S10 新固件</h3>
<ul>
<li>在「新狗系统」启用 S10。确认机器狗趴稳、老系统空闲，再切到新系统。状态码 4、4097 或 256 表示趴下，0 和 3 需要目视确认。按「取得控制」后才能移动或操作机械臂。</li>
<li>「行走」预设显示前后广角和腕部彩色。「机械臂和抓取」显示彩色和深度。「导航和地图」可切室内地图或共享户外卫星图。「环视」显示四路广角。「全部画面」同时打开六路，使用移动热点时按需选择。</li>
<li>户外定位有效后可以画点，开走前等待双天线航向就绪。手动接管会暂停户外任务，可以点「继续」。室内先加载地图并等定位可信，选目标点后开始导航。方向键会取消室内任务。</li>
<li>先让底盘低位静止，再使能机械臂。选点求解使用腕部同步快照，拍照后移动机械臂会使求解结果失效。收到「已受理」时继续观察进度和最后回执。</li>
<li>机器狗静卧时可点「开始录像」，看完点「停止录像」。录像归档后从记录或监视台回放，需要平台已配置并启用录像。</li>
</ul>
<h3 id="m-s10-walk">站起来、走动（「准备 · 走动」页）</h3>
<div class="flowd"><b>① 站立</b><i>→</i><b>② 进入 RL 控制</b><i>→</i><b>③ 选步态（平地 / 楼梯）</b><i>→</i><b>④ 按住移动</b></div>
<ol>
<li><b>站立</b>：狗会先自动把机械臂收回安全位，再站起来。</li>
<li><b>进入 RL 控制（可走状态）</b>：RL 控制是用强化学习训练出来的行走控制。官方说明是"站好以后再进入 RL 控制"，进入后摇杆（这里是方向键）发速度让狗走。不在这个状态时，方向键是灰的。</li>
<li><b>选步态</b>：平地步态用于平地，楼梯步态用于上下台阶。<span class="tbd">待狗方确认</span> S10 两种步态的具体区别、默认是哪种。</li>
<li><b>按住移动</b>：速度可以调（直线 0.01–0.15 m/s，转向 0.01–0.30 rad/s，这是狗方程序的限制），按住时不能改，松手后再按才生效。</li>
</ol>
<p>用完：松手；要用机械臂就按「趴下」。软急停（阻尼）以后约 3 秒狗进入空闲，之后从①「站立」重新开始；狗刚开机时也可能在空闲。</p>
<h3 id="m-s10-map">画地图、定位（「建图」页）</h3>
<div class="flowd"><b>A① 开始建图</b><i>→</i><b>A② 按住移动绕场</b><i>→</i><b>A③ 保存</b><i>……</i><b>B① 加载地图</b><i>→</i><b>B② 看定位可信度</b><i>→</i><b>B③ 不可信就重新定位</b></div>
<ul>
<li>建图和导航用的是狗方装的程序（RTAB-Map 建图、Nav2 导航）。S10 标准版本身不带建图导航（官方产品页写明这两项是 S10 Pro 才有）。</li>
<li>画新地图：开始建图，绕场慢慢走一圈（左边切到「二维地图」或「点云」看地图长出来），起个名字保存。</li>
<li>用已有地图：加载，看定位可信度；不可信时按「重新定位」，或者告诉狗它现在大概在哪（设为初始位姿）。</li>
<li>「清空并重建」会丢掉没保存的地图，要勾选确认才能按。</li>
</ul>
<h3 id="m-s10-nav">导航到一个点（「导航」页）</h3>
<div class="flowd"><b>① 定位可信</b><i>→</i><b>② 机械臂收好</b><i>→</i><b>③ 填目标坐标</b><i>→</i><b>④ 导航到目标</b></div>
<ul>
<li>「切换导航模式」在「更多」里：把狗的使用模式切成导航（狗方说明：使用模式 = 1）。导航本身不要求先切；切过去以后平台和狗方网页都没有切回来的按钮，所以要确认才发。<span class="tbd">待狗方确认</span> 这个模式是做什么的。</li>
<li>坐标是狗自己地图里的位置（米），不是经纬度。</li>
<li>"导航已开始"只代表狗开始走了，到没到看导航状态。要停：「取消导航」或右栏下面的「停止」（两个一样；S10 正在做别的长动作时会被拒）。</li>
<li>导航没有心跳：平台断线时狗很可能继续走，这时只能长按软急停（指令还发得出去时）或用实体遥控器。导航中平台把姿态、步态、地图按钮灰掉——这是平台的规定，狗本身不拦。</li>
</ul>
<h3 id="m-s10-arm">机械臂（「机械臂」页）</h3>
<div class="flowd"><b>先趴下</b><i>→</i><b>点动 / 输入角度 / 夹爪</b><i>→</i><b>收回至安全位</b><i>→</i><b>再站立</b></div>
<ul>
<li>机械臂（包括「收回至安全位」）要狗<b>趴下</b>，或空闲且低位静止（离地 0–0.15 m、几乎不动）才能动，关节角数据也要是新的（2 秒内）。条件不满足时页面顶部会写原因，并给「趴下」按钮。</li>
<li>点动：按住某个关节的 ＋ / −，松手停（和按住移动一样靠心跳，约 0.6 秒收不到就停；切到别的程序或设备也停）。输入角度：填 6 个角度后执行，结果误差超过 1° 算没完成。</li>
<li>夹爪的结果只核对开口：夹住东西时会停在比目标大的开口（例如目标 0 mm、停在 46 mm），显示“夹爪停下”，不算失败。</li>
<li>「停止机械臂动作」：取消后面的动作，停在原处；不松夹爪，不是硬件急停。</li>
</ul>
<h3 id="m-s10-grasp">视觉抓取、萝卜一键抓取（「抓取」页）</h3>
<div class="flowd"><b>趴下</b><i>→</i><b>1 拍照</b><i>→</i><b>2 在照片上点目标</b><i>→</i><b>3 求解（不动）</b><i>→</i><b>4 执行到悬停位</b><i>→</i><b>放下、夹紧、抬起</b><i>→</i><b>用完：张开、收回至安全位、再站立</b></div>
<ul>
<li>照片 90 秒内可以求解，求解结果 30 秒内可以执行，过期要重来。拍照后到执行悬停位之前别动机械臂：当前关节和拍照时差超过 2° 狗会拒绝执行（点动按钮会灰掉）。<span class="tbd">待狗方确认</span> 夹着东西能不能直接站立（站立会自动收臂）。</li>
<li>萝卜一键抓取：识别 → 移动到观察位 → 一键抓取。开始会张开夹爪，完成后保持夹着，失败不会自动重试。会不会移动底盘<span class="tbd">待狗方确认</span>。</li>
</ul>

<h2 id="m-lite3">5. Lite3（云深处绝影 Lite3）</h2>
<div class="flowd"><b>① 取得控制</b><i>→</i><b>② 起立</b><i>→</i><b>③ 按住移动</b></div>
<p>需要时再按：「移动模式」（方向键不走时）、「低速步态」（想走慢些时）。</p>
<ol>
<li><b>取得控制</b>：同一时间只能有一处控制 Lite3。在这里取得控制后，别的浏览器页面、别的电脑都动不了它，直到你点「释放」。切到别的设备或别的程序时狗会停下，控制权还在；网络卡 0.5 秒狗先停下，3 秒没联系才交出控制；离开这个页面、关掉页面时会自动释放。控制权一旦失去，不会自动重新取得，要再点「取得控制」。</li>
<li><b>起立</b>：厂家的起立 / 趴下是同一个切换指令，在趴下和站立之间轮流切换；平台按钮上写的是这次按下去会做什么（趴着时是「起立」，站着时是「趴下」），状态没更新或正在起立时按钮是灰的。开机后第一次起立，狗会先初始化关节（约 10 秒）再站起来。按一次后看状态，别连按（3 秒内不能再按）。</li>
<li><b>按住移动</b>：只有一档速度（按下就是这个方向的全速）。可以同时按几个键：W+A 斜着走，W+Q 边走边转。</li>
</ol>
<p><b>移动模式</b>：官方说明 Lite3 站起来后有两种模式——<b>原地模式</b>下方向键只让身体前后左右歪、原地扭，不会走；<b>移动模式</b>下方向键才是前后左右走和转弯。11-10 平台记下的指令里，起立后没按「移动模式」，按方向键狗也走了、转了（软急停后重新起立也一样），所以它不再是必经的一步。如果按方向键狗只歪身体、不往前走，按一次「移动模式」再走；重复按没有坏处。</p>
<p><b>低速步态</b>：平地上慢速走的步态（官方还有中速、高速）。官方说明步态只能在移动模式下切换：按了没变慢，先按「移动模式」再按「低速步态」。</p>
<p>被别的页面或电脑控制时，你不能控制；必须叫停时按「停止」，会同时解除对方的控制。狗方的老控制台 11-10 起已停用，狗方网页不能再控这只狗。</p>
<p>软急停后狗自动趴下。11-10 实测，之后按「起立」就能重新站起来；站不起来时请狗旁的人用实体遥控器处理。</p>
<p>电量低于 35% 要尽快充电；<b>低于 20% 狗进入低电保护，不再响应运动指令</b>（官方说明）。狗自己趴下了、电量又不低，可能是过热保护：等冷却后再起立（官方常见问题建议约 10 分钟）。进入失控保护（摔倒或腿失控）时，官方做法是按 STOP 让它趴下、再重启狗——请狗旁的人处理。</p>
<p><b>右栏怎么看</b>（11-11 起，平台知道的 Lite3 信息都在这里）：下一步提示下面是<b>常驻的 8 个数</b>——电量、运动状态、速度、状态包多久前、GPS 星数、朝向、深度前方（深度相机看到的正前方距离）、雷达前方（导航避障开着时雷达看到的正前方最近的障碍）；不滚动、不折叠。再下面是可以折叠的几组，点标题折叠或展开，浏览器会记住：<b>准备 · 走动</b>（上面这些步骤）、<b>导航（户外 GPS）</b>、<b>运动与姿态</b>（运动状态、步态码、姿态、角速度、机身和世界速度、加速度、运动主机位置、固件）、<b>位置与朝向</b>（定位质量、经纬度、海拔、星数和精度因子、地面速度、行进方向、朝向、天线、导航用的融合位置）、<b>板卡与视频</b>（板卡程序版本、新老模式、谁在控、板卡最近的错误、彩色和深度视频在不在推、各项数据多久前）。折起来的组在标题后面写一行摘要。底部「详细信息」的「原始返回」是平台从新狗系统拿到的这只狗的全部原始数据。11-10 起 Lite3 由新狗系统控制，没有老系统的「SDK」「控制模式」「图像源」「停止计数」。</p>
<h3 id="m-lite3-nav">户外导航</h3>
<p>狗报了导航能力才有（板卡装了导航并在配置里打开）。在地图上给狗点一个目标、或者画一条多点路线，狗自己走过去。</p>
<ol>
<li><b>看准备情况</b>：GPS、朝向、定位、雷达哪项不行，导航区写着。双天线可在原地确认朝向，等待期间可以画路线。单天线机型可用前向直行对齐。</li>
<li><b>选目标或画路线</b>：「点目标」点一下；「画路线」连续点，点可以拖、可以删。平台当场检查：出了允许区域、离狗太远、点太多都会标出来。</li>
<li><b>开始</b>：要先取得控制、让狗站好。确认框里看一眼点数、总长、避障、速度档位、到达半径，勾「狗已站好」。</li>
<li><b>走的时候</b>：能暂停、继续、结束、换速度档位、开关自动避障。按方向键就是人工接管：狗按你的方向走，导航暂停，松手后点「继续」接着走。停止、软急停随时能按，导航跟着结束。</li>
</ol>
<p><b>狗自己会停下</b>：和平台断开 3 秒先停下等平台，网络回来也不自己走，要点「继续」；断开 10 秒导航结束。你的页面 60 秒没动静（例如切到后台太久）会暂停。GPS 变差、朝向对齐过期、定位不更新会暂停。自动避障开着时，雷达没数据、前方有障碍停了 20 秒、规划不出路线也会暂停，这时可以绕开障碍、关掉避障或者接管。走出允许区域、超时、姿态倾斜超过 15° 会结束。离开实时监控页会交出控制，导航随之结束。导航中刷新页面或浏览器崩了，导航照走；新页面等原来的页面 5 秒没动静后，按「接回控制」接着操作。</p>
<p><b>关掉自动避障</b>：狗沿直线走，不绕障碍，也不会因为障碍停下；其他检查照常。关着时卡片和地图上一直写着「避障关」。</p>

<h2 id="m-terms">6. 名词解释</h2>
<table class="t"><tr><th style="width:150px">词</th><th>白话</th><th style="width:190px">要请狗方说明的</th></tr>
<tr id="g-rl"><td>RL 控制（可走状态，S10）</td><td>用强化学习训练出来的行走控制。站好以后才能进入；进入后摇杆（方向键）发速度让狗走。平台的「按住移动」要求狗处在这个状态。</td><td>狗方代码判断的"运动状态 17"和官方状态的对应关系</td></tr>
<tr id="g-stand"><td>站立 / 趴下（S10）</td><td>让狗站起来 / 趴下。站立前狗会先自动把机械臂收回安全位。机械臂只能在趴下，或空闲且低位静止时用。</td><td></td></tr>
<tr id="g-gait"><td>平地 / 楼梯步态（S10）</td><td>走路的方式：平地用平地步态，上下台阶用楼梯步态。</td><td><span class="tbd">待狗方确认</span> 具体区别、默认是哪种、按住移动要求哪种（狗方接口会检查步态）</td></tr>
<tr id="g-damp"><td>阻尼（S10 软急停）</td><td>关节不再出力，只保留阻尼，狗会软下来；3 秒后进入空闲，之后要重新站立。</td><td>实物上是趴下还是坐下、会不会摔</td></tr>
<tr id="g-idle"><td>空闲（S10）</td><td>刚开机、或软急停 3 秒后的状态，关节不出力。空闲时只能站立；空闲且低位静止时也能用机械臂。</td><td></td></tr>
<tr id="g-zero"><td>标零（S10）</td><td>让关节重新找零位（关节初始化）。云深处 Lite3 说明书里同类操作叫"回零"，用于关节丢失位置时，只能在趴着时做。</td><td><span class="tbd">待狗方确认</span> S10 上的具体做法和前提</td></tr>
<tr id="g-navmode"><td>切换导航模式（S10）</td><td>把狗的使用模式切成导航，让狗方装的导航程序来开狗（狗方说明：使用模式 = 1）。</td><td><span class="tbd">待狗方确认</span> 这个模式是做什么的；怎么切回来（平台和狗方网页都没有切回来的按钮）</td></tr>
<tr id="g-sdk"><td>SDK 模式（S10）</td><td>云深处的二次开发模式，要厂家给的授权码才能在手柄上开启。狗方网页上这个开关是灰的。</td><td></td></tr>
<tr id="g-toggle"><td>起立 / 趴下（Lite3）</td><td>一个按钮在趴下和站立之间轮流切换。开机后第一次起立会先初始化关节（约 10 秒）。不能连按，失败也不会自动重发。</td><td></td></tr>
<tr id="g-moving"><td>移动模式 / 原地模式（Lite3）</td><td>移动模式：方向键让狗走和转弯。原地模式：方向键只让身体前后左右歪、原地扭，不会走。lite3-01 起立后不按「移动模式」也能走（11-10 实测）；方向键不走时再按。</td><td></td></tr>
<tr id="g-low"><td>低速步态（Lite3）</td><td>平地上慢速走的步态（官方另有中速、高速）。只能在移动模式下切换。不是趴下。</td><td></td></tr>
<tr id="g-estop"><td>软急停</td><td>S10：进入阻尼，关节不再出力，狗软下来。Lite3：狗自动趴下；11-10 实测，之后按「起立」能重新站起来。都不是断电。</td><td></td></tr>
<tr id="g-stop"><td>停止</td><td>狗：S10 停掉正在做的那件事（走、导航、机械臂；其他长动作不能中途取消）；Lite3 停下并解除控制（谁的控制都解除）。飞机：停止 · 悬停。</td><td></td></tr>
<tr id="g-trust"><td>定位可信度</td><td>狗对"我在地图上哪个位置"有没有把握。不可信时狗会拒绝导航。</td><td><span class="tbd">待狗方确认</span> 有哪些取值；"撤回"是什么意思</td></tr>
<tr id="g-mapping"><td>建图模式 / 定位模式</td><td>建图：一边走一边画新地图。定位：用保存好的地图确定狗在哪。</td><td></td></tr>
<tr id="g-reloc"><td>重新定位 / 初始位姿</td><td>重新定位：让狗在当前地图里重新找自己。初始位姿：告诉狗"你现在大概在地图的这里、朝这个方向"。</td><td>地图坐标原点和方向</td></tr>
<tr id="g-ik"><td>反解</td><td>根据"机械臂末端要到哪"算出六个关节各转多少度。"就绪"表示这套计算现在能用。</td><td></td></tr>
<tr id="g-joint"><td>关节角 J1–J6</td><td>机械臂六个转轴的角度：J1 底座旋转、J2 肩、J3 肘、J4 腕旋转、J5 腕俯仰、J6 夹爪旋转。</td><td></td></tr>
<tr id="g-jog"><td>点动</td><td>按住让一个关节或末端慢慢动，松手停。</td><td></td></tr>
<tr id="g-hover"><td>悬停位</td><td>机械臂停在目标正上方（还没往下抓）的位置。</td><td></td></tr>
<tr id="g-enable"><td>启用电机（机械臂）</td><td>给机械臂电机上电。</td><td>板卡上有没有这个功能、什么时候需要</td></tr>
<tr id="g-lease"><td>心跳 / 租约（按住移动）</td><td>按住方向键时，浏览器每 0.1 秒告诉狗"我还按着"（心跳）。狗只在收到心跳后的一小段时间里继续动（S10 0.55 秒，机械臂点动 0.6 秒，Lite3 0.5 秒），心跳断了约这么久后应自动停——不是严格保证，要看画面。Lite3 官方也规定摇杆指令超过 250 毫秒没收到就停。</td><td></td></tr>
<tr id="g-ctl"><td>控制权（Lite3）</td><td>同一时间只能有一处控制 Lite3。控制权本身不会让狗动，只有按住方向键才会；停止和软急停不需要控制权，谁都能按，所以占着控制权不妨碍别人叫停。</td><td></td></tr>
<tr id="g-job"><td>长动作 / 一次只做一件事（S10）</td><td>S10 的大多数动作要执行一段时间，期间狗不接受别的动作（软急停、停止机械臂动作、结束按住除外）；大多数长动作不能中途取消。"完成"不等于"成功"，要看结果。</td><td></td></tr>
<tr id="g-state"><td>运动状态（Lite3）</td><td>官方定义的几种：趴下、准备起立、正在起立、站立（力控，站着或走着）、正在趴下、失控保护、姿态调整、回零、AI。</td><td>板卡返回的状态名和这几种的对应</td></tr>
<tr id="g-battery"><td>电量</td><td>Lite3 报的电量：低于 35% 要尽快充电，低于 20% 狗不再响应运动指令（低电保护）。S10 不提供电量。新系统两种固件格式都换算成百分比。</td><td></td></tr>
<tr id="g-fresh"><td>多久前</td><td>画面或数据是多久以前收到的。绿 = 新的，黄 = 变旧了，灰 = 过期或离线。S10 按狗自己的时钟算；Lite3 按板卡报的数据新旧和平台收到的时间算。</td><td></td></tr>
<tr id="g-link"><td>链路</td><td>S10：服务器到狗的来回时间，超过 500 ms 时狗可能拒绝按住移动。Lite3 新系统走 MQTT，不测这个数。</td><td></td></tr>
<tr id="g-depth"><td>深度图</td><td>用颜色表示远近的图。只是看的，不是避障。</td><td></td></tr>
<tr id="g-nav-avoid"><td>自动避障（Lite3 导航）</td><td>导航时按雷达看到的障碍绕开；正前方太近先减速、再停；停太久就暂停等人。可以按狗关掉：关掉以后不绕、不因为障碍停。</td><td></td></tr>
<tr id="g-nav-speed"><td>速度档位（Lite3 导航）</td><td>导航走的速度，狗报几档就能选几档（默认慢 0.12、中 0.2、快 0.3 米/秒）。狗没报档位时按它的默认速度。狗允许时还能在「自定」框里用键盘输入速度，最高 1.0 米/秒。按住移动不受影响。</td><td></td></tr>
<tr id="g-nav-radius"><td>到达半径</td><td>离目标点多近算到了，默认 3 米。GPS 本身有几米误差，设得太小狗会在点附近来回找。</td><td></td></tr>
<tr id="g-nav-align"><td>朝向对齐</td><td>单天线 GPS 不知道狗头朝哪。板卡用狗的惯导偏航角，在狗向前直走时用 GPS 走过的方向校正到以正北为准；对齐 15 分钟内有效。</td><td></td></tr>
<tr id="g-nav-dry"><td>只算不走</td><td>工程用（新狗系统页）：板卡照常规划、算出要走的速度，但不让狗动。</td><td></td></tr>
<tr id="g-depth-front"><td>中心深度</td><td>Lite3 深度画面左上角的数字：深度图中间一块（上下 30%–70%、左右 20%–80%）里最近的距离，取这块有效深度的 2% 分位数，几个噪点不算。括号里是这块里有效像素的比例；比例低时（反光、太近、超过 10 米）数字不可靠。深度图超过 0.5 秒没更新时只显示“—”。算法和老 Lite3 卡片一样，每秒算 5 次。只是看的，不是避障。</td><td></td></tr>
<tr id="g-cloud"><td>累计地图点云 / 实时雷达</td><td>累计：建图时攒下来的三维点（狗不动时不更新）。实时：雷达这一刻扫到的点。两者分开显示。</td><td>单位和坐标系</td></tr>
<tr id="g-pilot2"><td>Pilot 2</td><td>遥控器里的飞行 App。</td><td></td></tr>
<tr id="g-open"><td>开放平台 / 接入页</td><td>开放平台是 Pilot 2「云服务」里接入第三方平台的入口；在这里打开本平台的接入页、输入访问码，遥控器就接入了本平台。</td><td></td></tr>
<tr id="g-code"><td>访问码</td><td>进入本平台的口令，由平台负责人设定，不是大疆发的。</td><td></td></tr>
<tr id="g-license"><td>App ID / Key / License</td><td>在大疆开发者网站创建应用后得到的 3 项凭证；Pilot 2 用它们确认本平台被大疆允许接入。</td><td></td></tr>
<tr id="g-sn"><td>SN</td><td>设备序列号。</td><td></td></tr>
<tr id="g-props"><td>卸桨</td><td>把螺旋桨拆下来。这样即使误触发起飞，飞机也飞不起来。</td><td></td></tr>
<tr id="g-height"><td>相对起飞点高度 / 椭球高</td><td>相对起飞点：比起飞的地方高多少，平台上填的高度都是这个。椭球高：按 GPS 用的地球模型算的高度，飞机内部用它；在起飞点附近，椭球高 = 起飞点的椭球高 + 相对起飞点高度。</td><td></td></tr>
<tr id="g-inferred"><td>按推断参考系校验</td><td>大疆文档没写清用哪种高度的参数，平台按推断的那种发送和检查。外场已经确认推断是对的，这是设置页的默认值。</td><td></td></tr>
<tr id="g-drc"><td>控制权 / DRC（飞机）</td><td>控制权：平台控制飞机的权限，飞手在遥控器上同意才给，随时可以抢回。DRC：平台和飞机之间的实时控制通道，急停、相机需要它。</td><td></td></tr>
</table>

<h2 id="m-status">7. 常见状态和报错</h2>
<table class="t"><tr><th style="width:230px">看到</th><th>意思</th><th style="width:230px">怎么办</th></tr>
<tr><td>失败：已有操作正在执行</td><td>S10 正在做别的事（也可能是狗方网页正在按住移动）</td><td>看「正在执行」：能停的按「停止」，不能取消的等它结束</td></tr>
<tr><td>不能中途取消，紧急时长按软急停</td><td>站立、换步态、地图操作、拍照、识别这类动作狗方接口取消不了</td><td>等它结束（地图操作最长 90 秒）</td></tr>
<tr><td>夹爪停下：停在 46 mm（目标 0 mm）</td><td>夹爪碰到东西停住了；结果只核对开口</td><td>看画面是否夹住</td></tr>
<tr><td>电量 18%（红）</td><td>Lite3 低电保护，不响应运动指令</td><td>请狗方换电池</td></tr>
<tr><td>Lite3 自己趴下了</td><td>可能是过热保护，也可能是别处的指令</td><td>等冷却后再起立</td></tr>
<tr><td>失败：未收臂 / 不在 RL 状态</td><td>前提没满足</td><td>按右栏"下一步"的提示做</td></tr>
<tr><td>狗报告未完成：实际误差 1.8°</td><td>机械臂没到位（要求 ≤ 1°）</td><td>看画面，必要时重新执行</td></tr>
<tr><td>狗已返回，没有成功标志</td><td>狗没说成没成</td><td>看画面和状态确认</td></tr>
<tr><td>超时：狗没有回复</td><td>网络慢或狗忙</td><td>看链路和画面；不要连按</td></tr>
<tr><td>狗那边找不到这个任务</td><td>狗可能重启过</td><td>看狗现在的状态</td></tr>
<tr><td>画面已停 · 最后一帧 N 秒前</td><td>画面不是实时的</td><td>不要按这张画面判断；检查相机或网络</td></tr>
<tr><td>没有新画面</td><td>Lite3 超过 2 秒没收到新图</td><td>换图像源，或检查相机驱动</td></tr>
<tr><td>按住移动中，画面暂停刷新</td><td>S10 为了保证心跳暂停取图</td><td>松手后恢复</td></tr>
<tr><td>正在重新连接</td><td>短暂断开（5 秒内）</td><td>等几秒</td></tr>
<tr><td>离线</td><td>连不上（没开机或网络断了）</td><td>开机或查网络</td></tr>
<tr><td>失联</td><td>做事途中断了</td><td>请狗旁的人 / 飞手用实体遥控器</td></tr>
<tr><td>被别处控制</td><td>狗方网页或其他电脑在控制 Lite3</td><td>等对方释放；必须叫停就按「停止」</td></tr>
<tr><td>狗方服务重启过，控制已断开</td><td>Lite3 的访问凭据变了</td><td>重新「取得控制」；原来的指令不会重发</td></tr>
<tr><td>未确认停止</td><td>松手后的停止没得到回复</td><td>看画面；约 0.55 秒后应自动停，没停就长按软急停</td></tr>
<tr><td>链路 620 ms，狗可能拒绝移动</td><td>网络慢</td><td>等网络好转再走</td></tr>
</table>
<h2 id="m-src">8. 资料出处</h2>
<ul>
<li>Lite3：云深处《绝影 Lite3 Pro 用户手册》V2.0.0（2026-02-27）——第 5 页运动模式和步态、第 8 页 STOP 和起立/趴下按钮、第 9 页平地步态的速度档、第 12 页回零、第 18 页"3.5 回零 / 3.6 运动控制"、第 21 页急停。</li>
<li>Lite3：《运动主机通讯接口》（GitHub chenzk6/lite3_sdk 仓库里的转写，对应云深处《绝影 Lite3 运动主机通讯接口》）——1.2.2 起立/趴下"在趴下状态和初始站立状态之间轮流切换"、1.2.3 摇杆指令 250 毫秒超时、1.2.4 原地模式和移动模式、1.2.5"处于移动模式下时可调整步态"、1.3.1 状态表。第三方转写，可能和官方原文有出入。</li>
<li>S10：云深处 GitHub DeepRoboticsLab/sdk_deploy 仓库的 S10 说明（"站好以后再进入 RL 控制"、手柄按键、开启 SDK 模式要授权码）和 S10 状态机代码（阻尼 3 秒后回到空闲；空闲只能去站立；站立后去 RL 控制或趴下）。这是官方的二次开发示例，狗方的程序不一定完全一样。</li>
<li>S10：云深处官网山猫 S10 产品页（S10 标准版没有建图定位、自主导航，S10 Pro 才有）。</li>
<li>狗方：《机器狗接口文档》（2026-11-06）第一部分各接口和第二部分特别说明；狗方三个网页的快照（11-05）。</li>
</ul>`,x=e({MANUAL_BODY:()=>w,MANUAL_TOC:()=>S}),S=[{id:`m-safety`,label:`1. Read first: safety`,sub:!1},{id:`m-ui`,label:`2. Reading the Monitor page`,sub:!1},{id:`m-results`,label:`How command results are shown`,sub:!0},{id:`m-drone`,label:`3. Drones`,sub:!1},{id:`m-drone-flow`,label:`Typical workflow`,sub:!0},{id:`m-drone-prep`,label:`Three things to prepare`,sub:!0},{id:`m-drone-link`,label:`Connecting the RC to the platform`,sub:!0},{id:`m-drone-known`,label:`Settled in field tests`,sub:!0},{id:`m-drone-field`,label:`Still to test`,sub:!0},{id:`m-s10`,label:`4. S10 (Lynx S10)`,sub:!1},{id:`m-s10-new`,label:`S10 new firmware`,sub:!0},{id:`m-s10-walk`,label:`Standing up and walking`,sub:!0},{id:`m-s10-map`,label:`Mapping and localization`,sub:!0},{id:`m-s10-nav`,label:`Navigating to a point`,sub:!0},{id:`m-s10-arm`,label:`Robot arm`,sub:!0},{id:`m-s10-grasp`,label:`Visual grasp, one-tap radish grasp`,sub:!0},{id:`m-lite3`,label:`5. Lite3 (Jueying Lite3)`,sub:!1},{id:`m-lite3-nav`,label:`Outdoor navigation`,sub:!0},{id:`m-terms`,label:`6. Glossary`,sub:!1},{id:`m-status`,label:`7. Common states and errors`,sub:!1},{id:`m-src`,label:`8. Sources`,sub:!1}],C=`<span class="tbd">To confirm with dog team</span>`,w=`<h1>Guide · Monitor (drones + robot dogs)</h1>
<p class="lead">For first-time users: what to press at each step, why, and what to check when something goes wrong. Terms were checked against DEEP Robotics' official manuals and developer material (section 8); items marked ${C} could not be confirmed even after that.</p>

<h2 id="m-safety">1. Read first: safety</h2>
<div class="callout"><b>The emergency stop and soft stop over the network do not replace a physical remote controller.</b> The pilot and the person next to the dog keep a remote controller in hand the whole time.</div>
<ul>
<li><b>Emergency stop (drone), Soft stop (dog)</b>: at the very bottom of the right rail, one per device. They fire only after a <b>0.8 s long press</b>: a progress bar fills the button while you hold it, and letting go early sends nothing. After an emergency stop the drone hovers in place with the propellers still turning (field-tested 11-04; needs "DRC connected"). After a soft stop the S10's joints stop applying force and the dog goes limp; the Lite3 enters its protective state and lies down by itself. Both dogs have to stand up again afterwards.</li>
<li><b>Stop (dog)</b>: sent on a single click; stops what the dog is doing (walking, navigation, the arm and grasping). On the S10, standing up, lying down, changing gait, map operations, taking photos and detection cannot be cancelled midway through the dog team's interface; you have to wait for them to finish. In an emergency, long-press Soft stop. On the Lite3, "Stop" also releases anyone else's control.</li>
<li><b>The platform operates one device at a time</b>: the highlighted tab at the top is the device you are operating. The buttons for each device at the bottom of the right rail can be pressed at any time, and pressing them does not switch devices.</li>
<li><b>Hold to move bypasses obstacle avoidance</b>: the dog goes straight in the direction you press, so watch the video while you drive; the depth image is for viewing only.</li>
<li><b>When the "ago" time turns yellow or grey</b>, the video or data is not live. Do not base decisions on it.</li>
<li><b>Before you start</b>: someone is next to the dog with the physical remote controller in hand; for the Lite3 the official recommendation is at least 75% battery; the video's "ago" time is green. <b>When you are done</b>: S10, stow the arm and lie down; Lite3, lie down and release control.</li>
<li><b>In danger</b>: drone: the pilot takes control back on the remote controller → "Return home" on the platform → long-press "Emergency stop" on the platform. Dog: let go of the direction keys → "Stop" → long-press "Soft stop" → the person next to the dog uses the physical remote controller.</li>
</ul>

<h2 id="m-ui">2. Reading the Monitor page</h2>
<ul>
<li><b>Top tabs</b>: one per device (A and B are drones, S10 and Lite3 are dogs). Green dot: online; grey: "Offline"; red: "Link lost" (it dropped while doing something, which matters); a blinking dot means the platform is making it move right now. Click a tab to operate that device.</li>
<li><b>Main view</b>: the video of the device you are operating. The top-left corner says whose video it is and how long ago it was received.</li>
<li><b>Small tiles, bottom left</b>: the other online devices (map, drone video, dog cameras). Click a tile to show it in the main view; this <b>does not change the device you operate</b>, and the top then says "Operating S10".</li>
<li><b>Top of the right rail</b>: the panel of the device you are operating. A dog's panel starts with the <b>phase bar</b> (which step you are at) and <b>Next step</b> (what to press now, and why some buttons are grey). The buttons are numbered ①②③ in the order you use them.</li>
<li><b>Bottom of the right rail</b>: the safety buttons of every device. Offline devices fold into one line, "Offline: …"; click it to see their last data.</li>
<li><b>Hold to move</b> (when operating a dog, bottom right of the main view): the dog moves only while you hold a direction key. Letting go, or switching to another app or device, stops it at once. Keyboard: W/S forward/back, A/D sideways, Q/E or ←/→ turn (the same as the drone's virtual stick), Space lets go, Esc stops. Space is not a soft stop.</li>
<li>The <button class="qm" tabindex="-1">?</button> next to a term jumps to its explanation in this guide.</li>
</ul>
<h3 id="m-results">How command results are shown</h3>
<table class="t"><tr><th>Shown</th><th>Meaning</th></tr>
<tr><td>Sent, waiting for the dog…</td><td>The command went out; no reply yet.</td></tr>
<tr><td>Accepted by the dog, running N s</td><td>The S10 is doing it; the dog's progress is shown.</td></tr>
<tr><td>Dog reports done / Confirmed</td><td>Finished, and the device says it succeeded.</td></tr>
<tr><td>Dog reports not done: reason</td><td>Finished but did not meet the requirement (for example, the error was too large). <b>"Done" is not the same as "succeeded"</b>.</td></tr>
<tr><td>Received by the dog</td><td>The Lite3 only ever replies "received"; check the video and the state to see whether it actually did it.</td></tr>
<tr><td>Navigation started</td><td>The S10 has started moving on its own; check the navigation status to see whether it arrives.</td></tr>
<tr><td>Failed: reason / Timed out</td><td>Not done, or no reply. The platform never retries by itself; you decide whether to press again.</td></tr>
</table>

<h2 id="m-drone">3. Drones</h2>
<h3 id="m-drone-flow">Typical workflow</h3>
<div class="flowd"><b>Pilot connects</b><i>→</i><b>Request control</b><i>→</i><b>Take off</b><i>→</i><b>Task: Fly to / Orbit / Route / Target</b><i>→</i><b>Return home</b></div>
<ol>
<li>The pilot connects to the platform from "Cloud Service → Open Platform" in Pilot 2 on the remote controller (3.2); the top tab turns green.</li>
<li>Click "Request control" in the right rail and the pilot accepts on the remote controller. From then on the RC's sticks, dials, RTH button and stop button do nothing; the pilot can take control back at any time with "Take control" in Pilot 2.</li>
<li>"Take off": confirm the takeoff height and the RTH altitude.</li>
<li>Pick a task in the task bar; you can press "Stop · Hover" at any time.</li>
<li>"Return home", or the pilot takes control back.</li>
</ol>
<p>For your first time, or before going to the field, read in this order: <b>Preparation (3.1) → Connecting the RC to the platform (3.2) → Settled in field tests (3.3) → Still to test (3.4)</b>. Everything from the former "Field test · Guide for the drone lead" is here, updated with the results of the three field tests on 10-30, 11-04 and 11-05. The grey codes (such as 1-P1, 4-2) match the platform lead's field checklist; just quote the code when you talk it over.</p>

<h3 id="m-drone-prep">3.1 Three things to prepare</h3>
<p><b>① Register as a DJI developer and get 3 credentials</b> <span class="code">1-P1</span></p>
<p>You need an email address, and a credit card or phone number used only to verify your identity (DJI states that nothing is charged). The website is in English; the names in quotes are the buttons on the page.</p>
<ol>
<li>In a computer browser, open https://developer.dji.com/user; it redirects to the "Log in to DJI" page. If you have a DJI account, log in; if not, click "Create Your DJI Account" at the bottom of the page and register.</li>
<li>When the site asks for developer details or to verify a credit card or phone number, follow the prompts.</li>
<li>In the developer center, click "Apps" on the left, then "CREATE APP" on the right.</li>
<li>App Type: "Cloud API"; App Name: "UAV Field Test"; category: whichever is closest; description: "Field test of the drone mission platform"; submit.</li>
<li>Find the app activation email DJI sends you and click the link in it. If it has not arrived, check your spam folder.</li>
<li>Back in the developer center → "Apps" → open the app you just created to see the App ID, App Key and App License. Copy all three in full and send them to the platform lead (the License is long: copy and paste it, do not retype it). If any step is unclear, send the platform lead a screenshot.</li>
</ol>
<p><b>② Prepare the aircraft and the remote controller</b> <span class="code">1-P2</span></p>
<ul>
<li>Fully charge the aircraft batteries and the remote controller.</li>
<li>Bring the propellers, ideally with a spare set.</li>
<li>Photograph the version numbers: aircraft firmware, RC firmware, Pilot 2 version. Don't worry if you can't find them; once connected, the platform can read the aircraft firmware version.</li>
</ul>
<p><b>③ Decide how to get online in the field</b> <span class="code">1-P3</span></p>
<ul>
<li>The remote controller needs internet access in the field: join a Wi-Fi network with internet, or a phone hotspot.</li>
<li>With a phone hotspot, make sure you have enough data: live video uses roughly 0.5–1.5 GB per hour (estimated from DJI's rated video bitrate).</li>
<li>If you can, try it on the remote controller beforehand to make sure it connects to that Wi-Fi or hotspot.</li>
<li>The remote controller does not need to be on the same network as the server or the platform lead's computer.</li>
<li><b>Give each remote controller its own network</b> (its own 4G SIM or its own hotspot): in the 11-04 and 11-05 field tests both went out through the same network, and when it dropped, both went offline together.</li>
</ul>
<p>When all 3 are done, send the platform lead: the App ID, App Key and App License; photos of the version numbers (if you found them); one sentence on which network you will use in the field.</p>

<h3 id="m-drone-link">3.2 Connecting the RC to the platform</h3>
<p>Before you start: the remote controller has internet access. The aircraft can stay off; if it is on, <b>the propellers must be removed</b>.</p>
<div class="callout info"><b>Access page address</b> (enter it in Pilot 2): http://47.93.112.183:8081/pilot/index.html (field server). The port is 8081, not 8080, and the /pilot/index.html part is required.<br><b>Platform access code</b>: ask the platform lead. It has 32 characters: only the digits 0–9 and the lowercase letters a–f.</div>
<p><b>Steps</b> <span class="code">3-P1</span></p>
<ol>
<li>Connect the remote controller to a Wi-Fi network or hotspot with internet access.</li>
<li>Open Pilot 2 and tap "Cloud Service" on the home screen.</li>
<li>Tap "Open Platform" at the bottom right.</li>
<li>Enter the access page address above and tap "Connect" at the top right.</li>
<li>On the access page (in Chinese; its title reads "Drone mission platform · DJI Pilot 2 access"), enter the code in the "Platform access code" box, leave "Remember the access code on this RC" ticked, and tap "Connect to platform".</li>
<li>The page shows the results line by line: ✓ is success, ✗ is failure. Take a photo and send it to the platform lead.</li>
</ol>
<p><b>Remembering the code</b>: once remembered, the access page shows "Access code remembered, connecting automatically…" next time, so you don't have to type it again. If the code has been changed, the page says "The remembered access code is no longer valid; please enter it again". If this remote controller should not remember it, tap "Forget access code".</p>
<p>The page shows, in order: platform login succeeded → License check → RC SN → aircraft SN → set workspace → set platform info → load API module → load device cloud module → load route library module → load live video module → device cloud (MQTT) connected. When the platform has situational awareness on (the other drone shown on the Pilot 2 map), two more lines follow: "Load WS module" and "Load situational awareness module".</p>
<ul>
<li><b>RC SN</b>: a remote controller connecting for the first time shows "First connection" and the platform registers it automatically; the platform can operate it only after the platform lead enables it under "Devices" on the Settings page <span class="code">3-P2</span>. From then on it shows something like "Platform device A, enabled"; if it says "Not enabled yet", contact the platform lead.</li>
<li><b>The License check must be ✓</b>. A ✗ usually means one of the 3 credentials from 3.1 was copied wrongly: copy the App Key again in the developer center and send it to the platform lead (such keys are usually 32 characters; one missing character makes the check fail).</li>
<li><b>Aircraft SN</b>: shown when the aircraft is on; when it is off, the line says "No aircraft connected".</li>
</ul>
<p><b>After connecting</b></p>
<ul>
<li>Press the RC's back button to return to the Pilot 2 home screen, which shows the workspace "UAV field test" (its name is in Chinese).</li>
<li>As long as you don't log out, the remote controller stays online and keeps sending data to the platform.</li>
<li>To disconnect: go back into "Cloud Service → Open Platform" and tap the log-out button at the top right.</li>
<li>After the platform restarts (for example, for an update), log in once more on the access page, or the platform cannot start video.</li>
<li>Try not to re-enter the access page while video is on.</li>
</ul>
<p><b>If connecting fails</b>: photograph the line showing ✗ and send it to the platform lead. Common causes:</p>
<ul>
<li>Wrong address: the port is 8081, not 8080, and the /pilot/index.html part is required.</li>
<li>The remote controller is not connected to the internet.</li>
<li>Wrong access code.</li>
<li>The "device cloud (MQTT)" line: "… disconnected, reconnecting" is normal (Pilot 2 disconnects and reconnects straight away when you re-enter the access page) and turns into "✓ Reconnected" within a few seconds. If it still hasn't connected after 10 s it turns into a red ✗: swipe Pilot 2 away from the recent apps, open it again and go back into the access page; if that doesn't help, restart the remote controller (this happened once on 11-04; reopening Pilot 2 fixed it).</li>
</ul>
<p><b>Route sync check</b> <span class="code">3-★1</span>: after the platform lead clicks "Sync to RC" on the platform, the pilot finds the route in the Pilot 2 route library (the platform lead will tell you its name), downloads and opens it, checks that the number of waypoints, the heights and the waypoint actions match what the platform lead said, and reports back.</p>

<h3 id="m-drone-known">3.3 Settled in field tests</h3>
<p>These conclusions were tested in the field, and the platform is already set up accordingly; the brackets say which field test. From the original checklist, 4-1 control, 4-3 and 5-4 emergency stop, 4-7 RC losing network, 4-8 platform restart, 5-1 one-tap takeoff, 5-2 Fly to, 5-3 RTH, 6-1 point by point and 6-2 update in flight have all been tested; the results are in this table.</p>
<table class="t"><tr><th style="width:110px">What</th><th>Field result</th><th style="width:30%">So we do this</th></tr><tr><td><b>Entering heights</b></td><td>Every height entered on the platform is <b>relative to the takeoff point</b>. For the takeoff target height and Fly to targets, the platform converts to ellipsoid height before sending to the aircraft; the safe takeoff height and the RTH altitude are taken by the aircraft as relative to the takeoff point (10-30, 11-04).</td><td>On the Settings page, set "Check policy for heights with an unclear reference" to <b>Check by inferred reference</b> (the default). With "Dual check", takeoff first overshoots and then comes back down (on 10-30 it climbed to about 59 m before dropping back to 25 m), and the two drones' RTH altitudes cannot be kept apart either.</td></tr><tr><td><b>Laser rangefinder height</b></td><td>The target height from the laser rangefinder is <b>ellipsoid height</b> (10-30: hovering at 20 m and measuring the grass directly below, the laser gave 348.7 m; adding 20 m gives exactly the aircraft's ellipsoid height of 369 m).</td><td>On the Settings page, set "Laser height reference" to <b>ellipsoid height</b> (the default).</td></tr><tr><td><b>Control</b></td><td>After a request, the remote controller shows an authorization prompt; a few seconds after the pilot accepts, the platform shows "In control · DRC". From then on the RC's sticks, dials, RTH button and stop button do nothing.</td><td>Where the authorization prompt and the "Take control" button appear on screen has not been noted yet (4-2).</td></tr><tr><td><b>One-tap takeoff</b></td><td>The aircraft climbs straight up to the height entered and hovers (11-04: entered 20 m, held at 20.0 m). The safe takeoff height is at least 20 m (a DJI rule), so a platform takeoff goes to at least 20 m.</td><td>To go lower, the pilot takes off manually.</td></tr><tr><td><b>Emergency stop</b></td><td>The aircraft stops and hovers in place, <b>propellers still turning</b>; an RTH in progress is interrupted too (11-04: long-pressing Emergency stop at 25 m during RTH, the aircraft hovered at 25 m).</td><td>Emergency stop needs "DRC connected". To carry on after an emergency stop, send a new command (for example, Return home).</td></tr><tr><td><b>RTH</b></td><td>The aircraft reports its own RTH altitude (relative to the takeoff point: the platform sent 20 m, it reported 20 m), which the platform shows in the aircraft info; if the pilot changes it in Pilot 2, the platform sees that too (11-04). When only a few metres from the takeoff point, the aircraft returns at its current height without climbing (10-30).</td><td>Two drones flying at once: RTH altitudes at least 10 m apart, and neither below the highest waypoint of the route being flown (equal is fine).</td></tr><tr><td><b>Obstacle avoidance and trees</b></td><td>The aircraft's own obstacle avoidance keeps working under platform control: near tall trees it climbs by itself (11-04: set to 20 m, it actually rose to 25–29 m during Fly to and RTH). Drone B reported "Obstacle approaching" several times during takeoff and landing, and also briefly flew around obstacles between waypoints (11-05).</td><td>Keep routes and meeting points away from tall trees, or raise everything, leaving about 10 m above the canopy. Take extra care when two drones are kept apart by height: if a tree pushes one up, the height gap shrinks.</td></tr><tr><td><b>Fly to</b></td><td>When the target is lower than the aircraft, it flies level first and descends only near the point. During Fly to the aircraft keeps its camera pointed at the point it is heading for: when it is above the target it slowly tilts down, more the closer it gets; pressing "Down" on the platform meanwhile is turned back by the aircraft within 1–2 s (11-04, 11-05).</td><td>To control the gimbal, wait until it arrives and hovers. Fly at the same height as the target point and the camera won't tilt down.</td></tr><tr><td><b>Routes</b></td><td>With "Point by point", the aircraft reaches the set height at every point and hovers briefly before flying to the next. With "Update in flight", it turns toward the next point as it nears each waypoint without stopping, and may pass a waypoint before reaching the set height (11-04: set to 20 m, it passed waypoint 1 at 22 m). The waypoint option "Hover on arrival and wait for my confirmation" works: it hovers at the point and carries on after you click "Confirm, resume route" (11-05, both drones, 8 waypoints each).</td><td>Use point by point when every point must be at exactly the right height.</td></tr><tr><td><b>Video</b></td><td>Both drones' video can be watched at the same time. The first open retries automatically; if it keeps showing "Connecting video", click "Restart video" on the picture or in the video menu (11-05).</td><td>Try not to have the pilot re-enter the access page while video is on (on 11-05 one drone's stream stopped exactly when the access page was re-entered).</td></tr><tr><td><b>Picking a target with the laser rangefinder</b></td><td>Tap a target on the video to measure it: with the aircraft hovering, 25–50 m all measured fine; while the aircraft is moving it warns "Laser reading unstable" (11-05).</td><td>Hover first, then tap.</td></tr><tr><td><b>Orbit</b></td><td>The platform does not send it when the target is less than 10 m from the aircraft horizontally (as when the target is directly below). On 11-05 the first orbit sent to a real aircraft was rejected by the aircraft (error code 325001); the cause is still being investigated.</td><td>Don't rely on orbit for now.</td></tr><tr><td><b>Fly above target</b></td><td>It gets there; on arrival, the "Look at target" the platform sends automatically is rejected by the aircraft (error code 327019, target directly below), which does not affect the flight (11-05).</td><td>—</td></tr><tr><td><b>Network</b></td><td>When both remote controllers go out through the same network, they drop offline together (once each on 11-04 and 11-05; on 11-05 both reconnected by themselves after a dozen or so seconds). When the network is slow, the position on the platform can lag reality by more than ten seconds (11-04: drone A lagged by 15–20 s).</td><td>Give each its own network. When the network is slow, go by what the pilot sees.</td></tr><tr><td><b>After a platform restart</b></td><td>After the platform restarts (for example, after an update), the remote controller must log in again on the access page before the platform can start video again; otherwise the platform says the RC has not reported a usable live stream (11-05).</td><td>After updating the platform, the platform lead tells the pilots to re-enter the access page.</td></tr></table>

<h3 id="m-drone-field">3.4 Field test: still to test (platform lead and pilot together)</h3>
<div class="callout"><b>Safety rules (for every step)</b>
<ul>
<li>Both stay in voice contact the whole time (radio or phone).</li>
<li>The platform lead says each command out loud before sending it, and sends it only after the pilot says "OK".</li>
<li>When the pilot says "Taking over", the platform lead stops everything at once.</li>
<li>The pilot has the final say on flight safety.</li>
</ul></div>
<p><b>Control: know this beforehand</b></p>
<ul>
<li>When the platform wants to control the aircraft, an authorization prompt appears on the remote controller; the platform gets control only after the pilot accepts.</li>
<li>While the platform has control, the RC's sticks, dials, RTH button and stop button do nothing.</li>
<li>Taking control back: the pilot taps "Take control" in Pilot 2; the platform lead can also click "Release control" in the "…" menu at the top of the right rail to hand control back to the pilot.</li>
<li>In danger, in this order: ① the pilot takes control → ② "Return home" on the platform → ③ long-press "Emergency stop" on the platform (the aircraft hovers in place; needs "DRC connected").</li>
</ul>
<p><b>Before every takeoff, the pilot checks</b>: the site is open, with nobody below or around; you are well away from tall trees, or the flight height leaves margin above the canopy; the battery is well charged (the platform requires at least 25% by default); the RC's network signal is stable; you know where "Take control" is and keep the remote controller in hand throughout.</p>
<p><b>First things on site</b></p>
<ul>
<li>The platform lead spends a few minutes adjusting the network settings (the public address in the field differs from the office's); meanwhile the pilot powers on and checks the aircraft.</li>
<li>The pilot confirms the remote controller is connected to the platform: the Pilot 2 home screen shows the workspace "UAV field test"; if not, connect again as in 3.2.</li>
<li>The platform lead confirms the platform shows "Connected" and the positions of the aircraft and the remote controller.</li>
<li>If the platform has been updated or its database reset, the platform lead checks the Settings page: "Check policy for heights with an unclear reference" is Check by inferred reference, "Laser height reference" is ellipsoid height, both devices are enabled, and the names A / B match the labels on the hardware.</li>
<li>When two drones fly at once, the two pilots cross-check the RTH altitude and RTH mode in Pilot 2 (it should be "Preset altitude"): at least 10 m apart, and neither below the highest waypoint of the route being flown.</li>
</ul>
<h4>On the ground · aircraft on, propellers off</h4>
<table class="t"><tr><th style="width:46px">Code</th><th style="width:130px">Test</th><th>How</th><th style="width:32%">Expect · record</th></tr><tr><td>4-2</td><td><b>Take control</b></td><td>The platform lead clicks "Request control" and the pilot accepts; then the pilot finds "Take control" in Pilot 2 and taps it.</td><td>The platform shows "Control lost" and the RC buttons work normally again. Note where the authorization prompt and the "Take control" button are on screen, and roughly how many seconds pass between the tap and the message on the platform.</td></tr><tr><td>4-4</td><td><b>Aircraft altitude limit</b></td><td>In the "…" menu at the top of the right rail (or the "Pre-flight" card), the platform lead changes "Aircraft altitude limit" to 30 and confirms; the pilot checks the max altitude in Pilot 2.</td><td>The platform shows the setting succeeded; the limit in Pilot 2 changes to 30 m. Note whether it changed.</td></tr><tr><td>4-5</td><td><b>Video latency</b></td><td>With video on, the pilot holds a phone showing a stopwatch in front of the camera.</td><td>The platform lead notes how far the picture lags behind the stopwatch.</td></tr><tr><td>4-6</td><td><b>Command response time</b></td><td>Nothing for the pilot to do; the platform lead looks under "All" in "Recent commands" in the right rail.</td><td>How long each command took from sending to being confirmed by the aircraft.</td></tr><tr><td>4-9</td><td><b>Gimbal speed</b></td><td>In the camera toolbar on the right of the main view, the platform lead sets the speed to "Fast" and holds gimbal "Up" or "Down" for 2 s; then sets "Slow" and holds for 2 s.</td><td>"Fast" turns about 100° in 2 s, "Slow" about 20° (see "Gimbal pitch" in the info panel). Note how far it actually turned.</td></tr></table>
<h4>Low altitude · propellers on, open and empty site, pilot holds the remote controller throughout</h4>
<table class="t"><tr><th style="width:46px">Code</th><th style="width:130px">Test</th><th>How</th><th style="width:32%">Expect · record</th></tr><tr><td>5-5</td><td><b>Emergency landing, forced landing</b></td><td>The pilot takes off manually and hovers low; the platform lead clicks "Request control", the pilot accepts, and once "DRC connected" shows, the platform lead clicks "Land ▾" → "Unlock for 30 s" → "Emergency landing" in the safety area and confirms. Test again: the pilot takes control, takes off manually and hovers; the platform lead requests control the same way and clicks "Forced landing".</td><td>The aircraft lands where it is. Note how each kind of landing behaves and how they differ.</td></tr><tr><td>5-6</td><td><b>Link loss in the air</b> (two runs)</td><td>The platform lead takes off with "Take off", then uses "Fly to" to send the aircraft toward a point. First run: on the way, the platform lead stops the platform on the server; second run: on the way, the pilot turns off the RC's network. The pilot watches and takes control if needed.</td><td>Note what the aircraft did each time (carried on, hovered, returned home…). Restore the platform or the network after each run.</td></tr><tr><td>5-9</td><td><b>RTH from above the RTH altitude</b></td><td>More than 50 m from the takeoff point and higher than the RTH altitude, the platform lead clicks "Return home" and confirms; then try once more within 20 m of the takeoff point.</td><td>Note whether the aircraft returns at its current height or first descends to the RTH altitude, and whether it lands straight away when close.</td></tr></table>
<h4>Routes · 2–3 waypoints, short distance, below the altitude limit</h4>
<table class="t"><tr><th style="width:46px">Code</th><th style="width:130px">Test</th><th>How</th><th style="width:32%">Expect · record</th></tr><tr><td>6-3</td><td><b>Running a route from Pilot 2</b></td><td>The platform lead first clicks "Release control", then "Sync to RC" for this route; the pilot finds it in the Pilot 2 route library, downloads and opens it, checks the number of waypoints, the heights and the waypoint actions, then runs it from Pilot 2.</td><td>The aircraft flies the route and its position shows on the platform map. Note whether Pilot 2 imports and runs it normally, and how it differs from running it from the platform. A waypoint's "wait for my confirmation" has no effect this way.</td></tr></table>
<p><b>To carry on</b>: do the next item only if the previous result was normal; if anything unexpected happens, stop and find out why.</p>
<p><b>When everything is tested</b>: the platform lead clicks "Release control" and the remote controller returns to normal. Together, pass the recorded results to the platform lead, who adds the conclusions to 3.3.</p>

<h2 id="m-s10">4. S10 (DEEP Robotics Lynx S10, with robot arm)</h2>
<p>The S10 is a wheel-legged robot from DEEP Robotics: four legs with a wheel at the end of each. The dog team has fitted it with a six-axis robot arm and a wrist camera, plus their own mapping and navigation software. The S10 does one thing at a time: while an action is running, the dog rejects other actions (except stops), so the other buttons are grey then.</p>
<p>The S10's basic states (official S10 developer material): <b>Idle</b> → <b>Stand</b> → <b>RL control</b> (can walk). From Stand or RL control it can <b>lie down</b>, and after lying down it can stand up again. Entering <b>Damping</b> at any time takes it back to Idle after 3 s, and it then has to stand up again.</p>
<h3 id="m-s10-new">S10 new firmware</h3>
<ul>
<li>Enable the S10 on the New Dog System page. Switch after confirming the dog is lying and the old system is idle. States 4, 4097 and 256 indicate lying. Confirm states 0 and 3 visually. Take control before driving or operating the arm.</li>
<li>Walk shows front and rear wide-angle views and wrist RGB. Arm and grasp adds wrist depth. Navigation and map offers the indoor or shared outdoor map. Surround shows four wide-angle views. All feeds starts all six streams.</li>
<li>Plot outdoor points once GPS is available and wait for dual-antenna heading before starting. Manual input pauses an outdoor route. For indoor navigation, load a map, wait for trusted localization, select a point and start. Direction keys cancel the indoor goal.</li>
<li>Enable the arm with the chassis low and stationary. Solve from a synchronized wrist snapshot. Moving the arm invalidates an earlier solution. Follow task progress and the final reply after the dog accepts a command.</li>
<li>Use Start recording and Stop recording while the dog is stationary. Replay the archived video from the record or watch station. The platform must have recording configured and enabled.</li>
</ul>

<h3 id="m-s10-walk">Standing up and walking (the "Prepare · Walk" tab)</h3>
<div class="flowd"><b>① Stand up</b><i>→</i><b>② Enter RL control</b><i>→</i><b>③ Choose gait (flat / stairs)</b><i>→</i><b>④ Hold to move</b></div>
<ol>
<li><b>Stand up</b>: the dog first stows the arm in its safe position by itself, then stands up.</li>
<li><b>Enter RL control (walking state)</b>: RL control is a walking controller trained with reinforcement learning. The official instruction is "stand first, then enter RL control"; once in it, the joystick (here, the direction keys) sends velocities that make the dog walk. Outside this state the direction keys are grey.</li>
<li><b>Choose a gait</b>: the flat gait is for flat ground, the stairs gait for going up and down steps. ${C} how the S10's two gaits differ and which one is the default.</li>
<li><b>Hold to move</b>: the speed is adjustable (straight 0.01–0.15 m/s, turning 0.01–0.30 rad/s; these are limits of the dog team's software). It can't be changed while you hold; a new value takes effect the next time you press after letting go.</li>
</ol>
<p>When you are done: let go; to use the arm, press "Lie down". After a soft stop (damping) the dog goes idle in about 3 s; start again from ① "Stand up". A dog that has just been powered on may also be idle.</p>
<h3 id="m-s10-map">Mapping and localization (the "Mapping" tab)</h3>
<div class="flowd"><b>A① Start mapping</b><i>→</i><b>A② Hold to move around the site</b><i>→</i><b>A③ Save</b><i>……</i><b>B① Load map</b><i>→</i><b>B② Check localization confidence</b><i>→</i><b>B③ Relocalize if not trusted</b></div>
<ul>
<li>Mapping and navigation use software the dog team installed (RTAB-Map for mapping, Nav2 for navigation). The standard S10 has no mapping or navigation of its own (the official product page lists both as S10 Pro features).</li>
<li>New map: start mapping, walk slowly once around the site (switch the left side to "2D map" or "Point cloud" to watch the map grow), give it a name and save it.</li>
<li>Existing map: load it and check the localization confidence; if it isn't trusted, press "Relocalize", or tell the dog roughly where it is now (set the initial pose).</li>
<li>"Clear and rebuild" throws away any unsaved map; you have to tick a confirmation before you can press it.</li>
</ul>
<h3 id="m-s10-nav">Navigating to a point (the "Navigation" tab)</h3>
<div class="flowd"><b>① Localization trusted</b><i>→</i><b>② Arm stowed</b><i>→</i><b>③ Enter target coordinates</b><i>→</i><b>④ Navigate to target</b></div>
<ul>
<li>"Switch to navigation mode" is under "More": it switches the dog's usage mode to navigation (dog team's note: usage mode = 1). Navigation itself does not require switching first; once switched, neither the platform nor the dog team's web page has a button to switch back, so it asks for confirmation before sending. ${C} what this mode is for.</li>
<li>Coordinates are positions in the dog's own map (in metres), not latitude and longitude.</li>
<li>"Navigation started" only means the dog has started walking; check the navigation status to see whether it arrives. To stop: "Cancel navigation" or "Stop" at the bottom of the right rail (they do the same; both are rejected while the S10 is doing another long action).</li>
<li>Navigation has no heartbeat: if the platform disconnects, the dog will most likely keep going, and then the only options are a long-press on Soft stop (if commands still get through) or the physical remote controller. During navigation the platform greys out the posture, gait and map buttons; this is the platform's rule, and the dog itself does not block them.</li>
</ul>
<h3 id="m-s10-arm">Robot arm (the "Arm" tab)</h3>
<div class="flowd"><b>Lie down first</b><i>→</i><b>Jog / enter angles / gripper</b><i>→</i><b>Stow to safe position</b><i>→</i><b>Stand up again</b></div>
<ul>
<li>The arm (including "Stow to safe position") moves only when the dog is <b>lying down</b>, or idle, low and still (0–0.15 m off the ground, barely moving), and the joint-angle data must be fresh (within 2 s). When these aren't met, the top of the page says why and offers a "Lie down" button.</li>
<li>Jog: hold a joint's + / − and let go to stop (it relies on a heartbeat like Hold to move: it stops after about 0.6 s without one, and also when you switch to another app or device). Enter angles: fill in the 6 angles and run; a result more than 1° off counts as not done.</li>
<li>The gripper result checks only the opening: when it grips something it stops at a wider opening than the target (for example, target 0 mm, stopped at 46 mm) and shows "Gripper stopped"; that is not a failure.</li>
<li>"Stop arm motion": cancels the rest of the motion and stops where it is. It does not release the gripper and is not a hardware emergency stop.</li>
</ul>
<h3 id="m-s10-grasp">Visual grasp, one-tap radish grasp (the "Grasp" tab)</h3>
<div class="flowd"><b>Lie down</b><i>→</i><b>1 Take photo</b><i>→</i><b>2 Tap the target on the photo</b><i>→</i><b>3 Solve (no motion)</b><i>→</i><b>4 Move to hover position</b><i>→</i><b>Lower, close, lift</b><i>→</i><b>When done: open, stow to safe position, stand up again</b></div>
<ul>
<li>A photo can be solved within 90 s, and a solution executed within 30 s; after that, start over. Don't move the arm between taking the photo and moving to the hover position: if the current joints differ from those at photo time by more than 2°, the dog refuses to execute (the jog buttons are greyed out). ${C} whether the dog can stand up directly while holding something (standing up stows the arm automatically).</li>
<li>One-tap radish grasp: detect → move to viewing position → one-tap grasp. It opens the gripper at the start, keeps holding when done, and does not retry by itself on failure. Whether it moves the base: ${C}.</li>
</ul>

<h2 id="m-lite3">5. Lite3 (DEEP Robotics Jueying Lite3)</h2>
<div class="flowd"><b>① Take control</b><i>→</i><b>② Stand up</b><i>→</i><b>③ Hold to move</b></div>
<p>Only when needed: "Moving mode" (if the direction keys don't walk the dog) and "Low-speed gait" (to walk slower).</p>
<ol>
<li><b>Take control</b>: only one place can control the Lite3 at a time. Once you take control here, other browser pages and other computers can't move it until you click "Release". Switching to another device or app stops the dog, but you keep control; if the network stalls for 0.5 s the dog stops first, and control is handed back only after 3 s without contact; leaving this page or closing it releases it automatically. Once control is lost it is not taken back automatically; click "Take control" again.</li>
<li><b>Stand up</b>: the maker's stand up / lie down is a single toggle command that alternates between lying and standing; the platform button says what this press will do ("Stand up" while lying, "Lie down" while standing), and is grey while the state hasn't updated or while the dog is standing up. On the first stand-up after power-on, the dog initializes its joints first (about 10 s) and then stands. Press once and watch the state; don't press repeatedly (it can't be pressed again within 3 s).</li>
<li><b>Hold to move</b>: there is only one speed (pressing means full speed in that direction). You can press several keys at once: W+A walks diagonally, W+Q turns while walking.</li>
</ol>
<p><b>Moving mode</b>: according to the official documentation, a standing Lite3 has two modes. In <b>in-place mode</b> the direction keys only tilt the body forward, back, left and right and twist it on the spot, without walking; in <b>moving mode</b> they make it walk forward, back and sideways and turn. In the commands the platform logged on 11-10, the dog walked and turned with the direction keys right after standing up, without "Moving mode" being pressed (also after standing up again after a soft e-stop), so it is no longer a required step. If the direction keys only tilt the body and the dog does not walk, press "Moving mode" once and walk again; pressing it again does no harm.</p>
<p><b>Low-speed gait</b>: a gait for walking slowly on flat ground (officially there are also medium- and high-speed gaits). According to the official documentation the gait can only be changed in moving mode: if the dog does not slow down, press "Moving mode" and then "Low-speed gait".</p>
<p>While it is controlled from another page or computer, you can't control it; if you must stop it, press "Stop", which also releases the other side's control. The dog team's old console has been stopped since 11-10, so their web page can no longer control this dog.</p>
<p>After a soft stop the dog lies down by itself. In the 11-10 test, pressing "Stand up" afterwards stood it up again; if it does not, ask the person next to the dog to use the physical remote controller.</p>
<p>Below 35% battery, charge it soon; <b>below 20% the dog enters low-battery protection and no longer responds to motion commands</b> (official documentation). If the dog has lain down by itself and the battery isn't low, it may be overheat protection: let it cool down before standing it up (the official FAQ suggests about 10 minutes). If it enters loss-of-control protection (it fell over or its legs went out of control), the official procedure is to press STOP so it lies down, then restart the dog; have the person next to the dog do this.</p>
<p><b>Reading the side panel</b> (since 11-11 everything the platform knows about the Lite3 is here): under the next-step line are <b>eight numbers that always stay</b>: battery, motion state, speed, status packet age, GPS satellites, heading, depth ahead (the distance straight ahead seen by the depth camera) and lidar ahead (the nearest obstacle straight ahead seen by the lidar while navigating with avoidance on); they neither scroll nor fold. Below them are groups that fold: click a title to fold or unfold it, and the browser remembers. <b>Prepare · walk</b> (the steps above), <b>Outdoor navigation (GPS)</b>, <b>Motion and attitude</b> (motion state, gait code, attitude, angular rate, body and world velocity, acceleration, motion host position, firmware), <b>Position and heading</b> (fix quality, latitude and longitude, altitude, satellites and HDOP, ground speed, course, heading, antenna, fused position for navigation) and <b>Board and video</b> (board software version, new / old system, who is in control, the board's last error, whether the colour and depth video are streaming, how old each kind of data is). A folded group shows a one-line summary after its title. "Raw reply" in the Details drawer at the bottom is all the raw data the platform has from the new dog system for this dog. Since 11-10 the Lite3 runs on the new dog system, so there is no old-system "SDK", "Control mode", "Image source" or "Stop count".</p>
<h3 id="m-lite3-nav">Outdoor navigation</h3>
<p>Only when the dog reports navigation (installed on the board and switched on in its config). Pick a goal on the map, or draw a route of several points, and the dog walks there by itself.</p>
<ol>
<li><b>Check readiness</b>: the navigation area says which of GPS, heading, localization and lidar is not ready. With dual antennas, draw the route while the board confirms heading at rest. Single-antenna units can align by walking straight ahead.</li>
<li><b>Pick a goal or draw a route</b>: "Pick goal" takes one click; "Draw route" takes successive clicks, and points can be dragged or deleted. The platform checks at once and marks points outside the allowed area, too far from the dog, or too many.</li>
<li><b>Start</b>: take control and stand the dog up first. In the dialog look over the number of points, total length, avoidance, speed level and arrival radius, and tick "The dog is standing".</li>
<li><b>While walking</b>: you can pause, continue, end, change the speed level and switch obstacle avoidance. Pressing a direction key takes over by hand: the dog follows your keys, navigation pauses, and "Continue" walks on after you let go. Stop and Soft stop work at any time and end the navigation.</li>
</ol>
<p><b>When the dog stops by itself</b>: 3 s without the platform it stops and waits; when the network is back it does not walk on by itself, press "Continue"; after 10 s the navigation ends. If your page is silent for 60 s (for example in the background too long) it pauses. Poor GPS, an expired heading alignment or localization not updating pause it. With avoidance on, no lidar data, an obstacle ahead for 20 s or no route found also pause it; then go around the obstacle, switch avoidance off, or take over. Leaving the allowed area, a timeout, or a tilt over 15° end it. Leaving the Monitor page releases control, which ends the navigation. If the page is reloaded or the browser crashes during navigation, the dog walks on; once the old page has been silent for 5 s, press "Take control back" on the new page to carry on.</p>
<p><b>Avoidance off</b>: the dog walks in straight lines, does not go around obstacles and does not stop for them; every other check stays. While it is off the card and the map show "Avoidance off".</p>

<h2 id="m-terms">6. Glossary</h2>
<table class="t"><tr><th style="width:150px">Term</th><th>In plain words</th><th style="width:190px">To ask the dog team</th></tr>
<tr id="g-rl"><td>RL control (walking state, S10)</td><td>A walking controller trained with reinforcement learning. Available only once the dog is standing; once in it, the joystick (the direction keys) sends velocities that make the dog walk. The platform's Hold to move needs the dog in this state.</td><td>How "motion state 17", which the dog team's code checks, maps to the official states</td></tr>
<tr id="g-stand"><td>Stand up / Lie down (S10)</td><td>Makes the dog stand up / lie down. Before standing up, the dog first stows the arm in its safe position by itself. The arm can only be used while the dog is lying down, or idle, low and still.</td><td></td></tr>
<tr id="g-gait"><td>Flat / stairs gait (S10)</td><td>How it walks: the flat gait on flat ground, the stairs gait for going up and down steps.</td><td>${C} the exact difference, which is the default, and which one Hold to move needs (the dog team's interface checks the gait)</td></tr>
<tr id="g-damp"><td>Damping (S10 soft stop)</td><td>The joints stop applying force and keep only damping, so the dog goes limp; after 3 s it goes idle and has to stand up again.</td><td>Whether the real dog lies down or sits, and whether it can fall over</td></tr>
<tr id="g-idle"><td>Idle (S10)</td><td>The state right after power-on, or 3 s after a soft stop; the joints apply no force. When idle, the dog can only stand up; when idle, low and still, the arm can also be used.</td><td></td></tr>
<tr id="g-zero"><td>Zeroing (S10)</td><td>Makes the joints find their zero position again (joint initialization). The DEEP Robotics Lite3 manual calls the same kind of operation "return to zero"; it is used when the joints have lost their position and can only be done while lying down.</td><td>${C} how it is done on the S10 and what it requires</td></tr>
<tr id="g-navmode"><td>Switch to navigation mode (S10)</td><td>Switches the dog's usage mode to navigation, so that the navigation software the dog team installed drives the dog (dog team's note: usage mode = 1).</td><td>${C} what this mode is for; how to switch back (neither the platform nor the dog team's web page has a button to switch back)</td></tr>
<tr id="g-sdk"><td>SDK mode (S10)</td><td>DEEP Robotics' secondary development mode; it can be turned on from the handheld controller only with an authorization code from the manufacturer. This switch is grey on the dog team's web page.</td><td></td></tr>
<tr id="g-toggle"><td>Stand up / Lie down (Lite3)</td><td>One button that alternates between lying down and standing. The first stand-up after power-on initializes the joints first (about 10 s). Don't press it repeatedly; a failure is not resent automatically.</td><td></td></tr>
<tr id="g-moving"><td>Moving mode / in-place mode (Lite3)</td><td>Moving mode: the direction keys make the dog walk and turn. In-place mode: the direction keys only tilt the body forward, back, left and right and twist it on the spot, without walking. lite3-01 walks after standing up without "Moving mode" (field test 11-10); press it only if the direction keys don't walk the dog.</td><td></td></tr>
<tr id="g-low"><td>Low-speed gait (Lite3)</td><td>A gait for walking slowly on flat ground (officially there are also medium- and high-speed gaits). Can only be changed in moving mode. It is not lying down.</td><td></td></tr>
<tr id="g-estop"><td>Soft stop</td><td>S10: enters damping; the joints stop applying force and the dog goes limp. Lite3: lies down by itself; in the 11-10 test, pressing "Stand up" afterwards stood it up again. Neither cuts the power.</td><td></td></tr>
<tr id="g-stop"><td>Stop</td><td>Dog: the S10 stops what it is doing (walking, navigation, the arm; other long actions can't be cancelled midway); the Lite3 stops and releases control (anyone's control). Drone: Stop · Hover.</td><td></td></tr>
<tr id="g-trust"><td>Localization confidence</td><td>Whether the dog is sure where it is on the map. When it isn't trusted, the dog refuses to navigate.</td><td>${C} what values it can take; what "withdrawn" means</td></tr>
<tr id="g-mapping"><td>Mapping mode / localization mode</td><td>Mapping: draws a new map while walking. Localization: uses a saved map to work out where the dog is.</td><td></td></tr>
<tr id="g-reloc"><td>Relocalize / initial pose</td><td>Relocalize: makes the dog find itself again in the current map. Initial pose: tells the dog "you are roughly here on the map, facing this way".</td><td>Origin and orientation of the map coordinates</td></tr>
<tr id="g-ik"><td>Inverse kinematics</td><td>Works out how far each of the six joints must turn from "where the end of the arm should go". "Ready" means this calculation can be used now.</td><td></td></tr>
<tr id="g-joint"><td>Joint angles J1–J6</td><td>The angles of the arm's six axes: J1 base rotation, J2 shoulder, J3 elbow, J4 wrist rotation, J5 wrist pitch, J6 gripper rotation.</td><td></td></tr>
<tr id="g-jog"><td>Jog</td><td>Hold to move one joint or the end of the arm slowly; let go to stop.</td><td></td></tr>
<tr id="g-hover"><td>Hover position</td><td>The arm stopped directly above the target (before reaching down to grasp).</td><td></td></tr>
<tr id="g-enable"><td>Enable motors (arm)</td><td>Powers up the arm's motors.</td><td>Whether the board has this function, and when it is needed</td></tr>
<tr id="g-lease"><td>Heartbeat / lease (Hold to move)</td><td>While you hold a direction key, the browser tells the dog "I'm still pressing" every 0.1 s (the heartbeat). The dog keeps moving only for a short time after each heartbeat (S10 0.55 s, arm jog 0.6 s, Lite3 0.5 s) and should stop by itself about that long after the heartbeat stops. This is not a strict guarantee; watch the video. The Lite3's official documentation also says it stops when no joystick command arrives for more than 250 ms.</td><td></td></tr>
<tr id="g-ctl"><td>Control (Lite3)</td><td>Only one place can control the Lite3 at a time. Holding control doesn't move the dog by itself; only holding a direction key does. Stop and Soft stop need no control and anyone can press them, so holding control doesn't keep others from stopping the dog.</td><td></td></tr>
<tr id="g-job"><td>Long action / one thing at a time (S10)</td><td>Most S10 actions take a while to run, and meanwhile the dog accepts no other action (except Soft stop, Stop arm motion and ending a hold); most long actions can't be cancelled midway. "Done" is not the same as "succeeded"; check the result.</td><td></td></tr>
<tr id="g-state"><td>Motion state (Lite3)</td><td>The official states: lying down, ready to stand, standing up, standing (force control, standing or walking), lying down (in progress), loss-of-control protection, posture adjustment, return to zero, AI.</td><td>How the state names the board returns map to these</td></tr>
<tr id="g-battery"><td>Battery</td><td>The battery level the Lite3 reports: below 35%, charge it soon; below 20% the dog no longer responds to motion commands (low-battery protection). The S10 does not report battery. The new system converts both firmware formats to a percentage.</td><td></td></tr>
<tr id="g-fresh"><td>"Ago" time</td><td>How long ago the video or data was received. Green = fresh, yellow = getting old, grey = stale or offline. The S10 is measured by the dog's own clock; the Lite3 by how fresh the board says its data is and when the platform received it.</td><td></td></tr>
<tr id="g-link"><td>Link</td><td>S10: the round trip from the server to the dog and back; above 500 ms the dog may refuse Hold to move. The Lite3's new system talks over MQTT and does not measure this.</td><td></td></tr>
<tr id="g-depth"><td>Depth image</td><td>An image that shows distance by colour. For viewing only; it is not obstacle avoidance.</td><td></td></tr>
<tr id="g-nav-avoid"><td>Obstacle avoidance (Lite3 navigation)</td><td>While navigating, goes around obstacles the lidar sees; slows and then stops when something is close straight ahead; pauses when stopped too long. Can be switched off per dog: then it neither goes around nor stops for obstacles.</td><td></td></tr>
<tr id="g-nav-speed"><td>Speed level (Lite3 navigation)</td><td>How fast navigation walks; you can pick from the levels the dog reports (by default slow 0.12, mid 0.2, fast 0.3 m/s). A dog that reports no levels uses its default speed. Where the dog allows it, a speed can also be typed into the "Custom" box, up to 1.0 m/s. Hold to move is not affected.</td><td></td></tr>
<tr id="g-nav-radius"><td>Arrival radius</td><td>How close to a point counts as arrived, 3 m by default. GPS itself is off by a few metres; too small a radius makes the dog search back and forth near the point.</td><td></td></tr>
<tr id="g-nav-align"><td>Heading alignment</td><td>A single-antenna GPS does not know which way the dog faces. The board takes the dog's IMU yaw and, while the dog walks straight ahead, corrects it to true north with the direction the GPS moved; an alignment holds for 15 minutes.</td><td></td></tr>
<tr id="g-nav-dry"><td>Plan only</td><td>For engineering (New dog system page): the board plans and computes the velocities as usual but does not move the dog.</td><td></td></tr>
<tr id="g-depth-front"><td>Centre depth</td><td>The number at the top left of the Lite3 depth video: the nearest distance in the middle of the depth image (rows 30–70 %, columns 20–80 %), taken as the 2 % quantile of the valid depths there, so a few noisy pixels do not count. In brackets: the share of valid pixels in that area; when it is low (reflections, too close, beyond 10 m) the number is not reliable. When the depth image has not been updated for over 0.5 s only "—" shows. Same method as the old Lite3 card, computed 5 times a second. For viewing only; it is not obstacle avoidance.</td><td></td></tr>
<tr id="g-cloud"><td>Accumulated map point cloud / live lidar</td><td>Accumulated: the 3D points collected during mapping (not updated while the dog stands still). Live: the points the lidar sees at this moment. The two are shown separately.</td><td>Units and coordinate frame</td></tr>
<tr id="g-pilot2"><td>Pilot 2</td><td>The flight app on the remote controller.</td><td></td></tr>
<tr id="g-open"><td>Open Platform / access page</td><td>Open Platform is the entry in Pilot 2's "Cloud Service" for connecting to third-party platforms; open this platform's access page there and enter the access code, and the remote controller is connected to this platform.</td><td></td></tr>
<tr id="g-code"><td>Access code</td><td>The password for this platform, set by the platform lead; it is not issued by DJI.</td><td></td></tr>
<tr id="g-license"><td>App ID / Key / License</td><td>The 3 credentials you get after creating an app on the DJI developer website; Pilot 2 uses them to confirm that DJI allows this platform to connect.</td><td></td></tr>
<tr id="g-sn"><td>SN</td><td>Device serial number.</td><td></td></tr>
<tr id="g-props"><td>Remove propellers</td><td>Take the propellers off. Then even if a takeoff is triggered by mistake, the aircraft can't fly.</td><td></td></tr>
<tr id="g-height"><td>Height above takeoff / ellipsoid height</td><td>Above takeoff: how much higher than the place it took off from; every height entered on the platform is this. Ellipsoid height: height on the earth model GPS uses, which the aircraft uses internally. Near the takeoff point, ellipsoid height = the takeoff point's ellipsoid height + height above takeoff.</td><td></td></tr>
<tr id="g-inferred"><td>Check by inferred reference</td><td>For parameters where DJI's documentation doesn't say which height they use, the platform sends and checks them using the reference it inferred. Field tests have confirmed the inference is right; this is the default on the Settings page.</td><td></td></tr>
<tr id="g-drc"><td>Control / DRC (drone)</td><td>Control: the platform's permission to control the aircraft. It is given only when the pilot accepts on the remote controller, and the pilot can take it back at any time. DRC: the real-time control link between the platform and the aircraft, needed for the emergency stop and the camera.</td><td></td></tr>
</table>

<h2 id="m-status">7. Common states and errors</h2>
<table class="t"><tr><th style="width:230px">You see</th><th>Meaning</th><th style="width:230px">What to do</th></tr>
<tr><td>Failed: another action is running</td><td>The S10 is busy with something else (or the dog team's web page is doing Hold to move)</td><td>Check "Running": if it can be stopped, press "Stop"; if it can't be cancelled, wait for it to finish</td></tr>
<tr><td>Can't be cancelled midway; in an emergency, long-press Soft stop</td><td>The dog team's interface can't cancel actions like standing up, changing gait, map operations, taking photos and detection</td><td>Wait for it to finish (map operations take up to 90 s)</td></tr>
<tr><td>Gripper stopped: at 46 mm (target 0 mm)</td><td>The gripper closed on something and stopped; the result checks only the opening</td><td>Check the video to see whether it is holding the object</td></tr>
<tr><td>Battery 18% (red)</td><td>Lite3 low-battery protection: it doesn't respond to motion commands</td><td>Ask the dog team to change the battery</td></tr>
<tr><td>The Lite3 lay down by itself</td><td>Possibly overheat protection, or a command from elsewhere</td><td>Let it cool down, then stand it up</td></tr>
<tr><td>Failed: arm not stowed / not in RL state</td><td>A precondition isn't met</td><td>Follow the "Next step" hint in the right rail</td></tr>
<tr><td>Dog reports not done: actual error 1.8°</td><td>The arm didn't reach its position (must be within 1°)</td><td>Check the video; run it again if needed</td></tr>
<tr><td>Dog returned without a success flag</td><td>The dog didn't say whether it succeeded</td><td>Check the video and the state</td></tr>
<tr><td>Timed out: no reply from the dog</td><td>Slow network, or the dog is busy</td><td>Check the link and the video; don't press repeatedly</td></tr>
<tr><td>The dog can't find this task</td><td>The dog may have restarted</td><td>Check the dog's current state</td></tr>
<tr><td>Video stopped · last frame N s ago</td><td>The video isn't live</td><td>Don't judge by this picture; check the camera or the network</td></tr>
<tr><td>No new frames</td><td>The Lite3 hasn't received a new image for more than 2 s</td><td>Switch the image source, or check the camera driver</td></tr>
<tr><td>Holding to move, video paused</td><td>The S10 pauses fetching images to keep the heartbeat going</td><td>It resumes when you let go</td></tr>
<tr><td>Reconnecting</td><td>Briefly disconnected (within 5 s)</td><td>Wait a few seconds</td></tr>
<tr><td>Offline</td><td>Can't connect (not powered on, or the network is down)</td><td>Power it on or check the network</td></tr>
<tr><td>Link lost</td><td>Disconnected in the middle of doing something</td><td>Have the person next to the dog, or the pilot, use the physical remote controller</td></tr>
<tr><td>Controlled elsewhere</td><td>The dog team's web page or another computer is controlling the Lite3</td><td>Wait for them to release it; if you must stop it, press "Stop"</td></tr>
<tr><td>Dog service restarted, control disconnected</td><td>The Lite3's access credentials have changed</td><td>"Take control" again; earlier commands are not resent</td></tr>
<tr><td>Stop not confirmed</td><td>The stop sent when you let go got no reply</td><td>Check the video; it should stop by itself after about 0.55 s, and if it doesn't, long-press Soft stop</td></tr>
<tr><td>Link 620 ms, the dog may refuse to move</td><td>Slow network</td><td>Wait for the network to improve before moving</td></tr>
</table>
<h2 id="m-src">8. Sources</h2>
<ul>
<li>Lite3: DEEP Robotics, "Jueying Lite3 Pro User Manual" V2.0.0 (2026-02-27): p. 5 motion modes and gaits, p. 8 the STOP and stand/lie buttons, p. 9 speed levels of the flat gait, p. 12 return to zero, p. 18 "3.5 Return to zero / 3.6 Motion control", p. 21 emergency stop.</li>
<li>Lite3: "Motion host communication interface" (a transcription in the GitHub repository chenzk6/lite3_sdk, corresponding to DEEP Robotics' "Jueying Lite3 Motion Host Communication Interface"): 1.2.2 stand/lie "alternates between the lying state and the initial standing state", 1.2.3 the 250 ms joystick command timeout, 1.2.4 in-place mode and moving mode, 1.2.5 "the gait can be adjusted while in moving mode", 1.3.1 the state table. This is a third-party transcription and may differ from the official original.</li>
<li>S10: the S10 notes in DEEP Robotics' GitHub repository DeepRoboticsLab/sdk_deploy ("stand first, then enter RL control", the controller buttons, an authorization code is needed to turn on SDK mode) and the S10 state machine code (damping returns to idle after 3 s; idle can only go to stand; from stand it goes to RL control or lies down). This is DEEP Robotics' official secondary-development example; the dog team's software may not be exactly the same.</li>
<li>S10: the Lynx S10 product page on the DEEP Robotics website (the standard S10 has no mapping, localization or autonomous navigation; only the S10 Pro does).</li>
<li>Dog team: "Robot dog interface document" (2026-11-06), the interfaces in part one and the special notes in part two; snapshots of the dog team's three web pages (11-05).</li>
</ul>`,T=[`aria-label`],E={class:`mt`},D=[`onClick`],O=[`innerHTML`],k=_(i({__name:`ManualContent`,props:{anchor:{},panel:{type:Boolean}},emits:[`close`],setup(e,{emit:i}){let _=e,y=i,b=l(null),{MANUAL_BODY:S,MANUAL_TOC:C}=d.value===`en`?x:v;function w(e){let t=b.value?.querySelector(`#${CSS.escape(e)}`);t&&(t.scrollIntoView({block:`start`}),t.tagName===`TR`&&(t.classList.remove(`hl`),t.offsetWidth,t.classList.add(`hl`)))}return c(()=>{_.anchor&&n(()=>w(_.anchor))}),t(()=>_.anchor,e=>e&&void n(()=>w(e))),(t,n)=>(o(),f(`div`,{class:h([`manual`,{panel:e.panel}]),"data-test":`manual`},[s(`nav`,{class:`mtoc`,"aria-label":p(m)(`使用说明目录`)},[s(`button`,{class:`btn btn-sm back`,"data-test":`manual-close`,onClick:n[0]||=e=>y(`close`)},u(e.panel?p(m)(`× 关闭说明（回到操作）`):p(m)(`← 回到实时监控`)),1),s(`div`,E,u(p(m)(`使用说明`)),1),(o(!0),f(g,null,a(p(C),e=>(o(),f(`a`,{key:e.id,class:h({sub:e.sub}),href:`#`,onClick:r(t=>w(e.id),[`prevent`])},u(e.label),11,D))),128))],8,T),s(`div`,{ref_key:`body`,ref:b,class:`mbody scroll`},[s(`article`,{innerHTML:p(S)},null,8,O)],512)],2))}}),[[`__scopeId`,`data-v-ed078be8`]]);export{k as t};