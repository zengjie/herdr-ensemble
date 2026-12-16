// 合奏看板：在 Herdr 里旁观一场 Ensemble 合奏。只看和跳转，不改任何状态。
// Props: { ensemble?: "编号", state_dir?: "状态根目录", role?: "status" }。
// - 完整看板作为一个 tab 打开，props 里带这一场的编号；合奏结束后 tab 留着，显示最近的帖子。
// - role 是 "status" 时画成状态栏里的单行小入口：只对应「当前显示的 space 里的合奏」，没有就什么都不画；
//   点它去那一场的看板 tab（已经有就切过去，没有就新开）。
//
// 数据：状态目录里的 ensemble.json、members.json、tasks.json、board.jsonl（格式见 src/ensemble/store.py），
// 以及投递进程写的 context.json（每位成员的对话有多长，格式见 src/ensemble/context.py；只读 limit 和 tokens、calls、compactions、measured_at）。
// 成员状态和此刻在做什么：Herdr 自己的实时数据 agents() / terminals()，不调 hc，不用定时器轮询。
// 文件变化：watchFolder。board.jsonl 只读新增的那一段（见 readBoard），不整份重读。

import { View, div, svg, image } from "gpui-kit";
import { v_flex, h_flex, ScrollHandle, TextView, InputState, Input } from "gpui-base";
import { agents, terminals, panes, spaces, theme, props, run, home, exec, readTextFile, watchFolder, checking, window as herdrWindow, shared, setShared, nextCommand } from "herdr";

const READ_BYTES = 256 * 1024; // 分段读，单条帖子超过这个大小时再扩大
const KEEP_POSTS = 500; // 内存里最多留多少条

// 帖子流离底部还有多少像素（内容为空时是 0；offset().y 是已经往下滚了多少，从不为负）。
function gapBelow(h) {
  const content = h.content_size().height;
  if (content === 0) return 0;
  return Math.max(0, content - h.viewport_size().height - h.offset().y);
}

// 帖子流现在停在哪：bottom 底部、near 离底部不到一屏、far 离底部超过一屏。决定底部浮出哪个按钮。
function scrollPlace(h) {
  const below = gapBelow(h);
  return below <= 1 ? "bottom" : below > h.viewport_size().height ? "far" : "near";
}
const NARROW = 720; // 低于这个值：一栏加页签；否则两栏（左栏成员加任务，右边动态）
const ASSETS = "mods/ensemble/assets/"; // 素材：全是单色 svg（fill 是 currentColor），用 svg() 显示并用 theme() 的颜色着色
// 成员卡上的乐器，也是 ens play 能用的八种音色（src/ensemble/cli.py 的 PLAY_INSTRUMENTS，顺序和名字一样，测试会比对）。
// 图标文件是 voice-<名字>.svg。长按演奏按钮选的就是这八种里的一种。
const INSTRUMENTS = ["harp", "piano", "celesta", "musicbox", "vibes", "marimba", "guitar", "flute"];
const VOICES = INSTRUMENTS.map((n) => `voice-${n}.svg`);
// 谱上的符号（assets 里的单色 svg，画布是正方形）：L 是画布边长，(hx, hy) 是符头中心在画布里的位置，HH 是符头的高度，
// 单位都是 svg 里的单位。谱号和反复记号的 HH 是整个符号的高度。从 assets 里的文件量出来，换文件要重量
const GLYPHS = {
  head: { file: "note-head.svg", L: 281, hx: 140.5, hy: 140.5, HH: 221 },
  whole: { file: "note-whole.svg", L: 331, hx: 165.5, hy: 165.5, HH: 221 },
  quarter: { file: "note-quarter.svg", L: 465, hx: 226, hy: 379, HH: 135 },
  half: { file: "note-half.svg", L: 466, hx: 227.5, hy: 379, HH: 137 },
  eighth: { file: "note-eighth.svg", L: 467, hx: 176, hy: 389, HH: 135 },
  clef: { file: "mark-clef.svg", L: 502, hx: 251, hy: 251, HH: 483 },
  repeatStart: { file: "mark-repeat-start.svg", L: 463, hx: 231.5, hy: 231.5, HH: 445 },
  repeatEnd: { file: "mark-repeat-end.svg", L: 463, hx: 231.5, hy: 231.5, HH: 445 },
};
// 每种乐器在谱上的固定位置：0 是第一线（最下面），每加 1 升半格，8 是第五线。都落在「间」上，相邻两种隔三度；没人接的在中间那条线（4）
// 谱上每个音符的位置由任务编号决定：0 是第一线，每加 1 上移半格。只用 C 大调五声音阶里的音，四个一组，三十二个音后从头再来。
// ens play 照同一段旋律发声（src/ensemble/play.py 的 MELODY），两处必须一字不差，测试会比对。
const MELODY = [0, 2, 3, 5, 3, 2, 3, 5, 6, 5, 3, 2, 3, 5, 6, 7, 9, 7, 6, 5, 6, 7, 5, 3, 2, 3, 5, 3, 2, 0, -1, 0];
const pitchOf = (k) => MELODY[(((parseInt(String(k.id).split("-").pop(), 10) || 1) - 1) % MELODY.length + MELODY.length) % MELODY.length];
const SIDE = 320; // 左栏宽度
const FEED_PAGE = 60; // 看板一次画多少条（再多每次重画都慢），更早的点「显示更早的帖子」再加载
const STALE_MS = 30 * 60 * 1000; // 指挥手上的事挂了这么久、而指挥又不在工作，就重新提醒
const SNAPSHOT_EVERY = 10000; // 快照最多这么久存一次（毫秒）
const FEED_MAX = 880; // 动态里每一行（帖子、日期分隔、事件）最宽多少，在栏里居中
// 场记发帖用的名字：中文场次是「场记」，英文场次是 "Scribe"（src/ensemble 里按合奏的 lang 选）
const isScribe = (name) => name === "场记" || name === "Scribe";

// 在同一个文件描述符上取文件标识、大小和内容，避免轮换时混读。只有完整行才推进游标。
const READ_SH = `set -e
exec 3< "$1"
info=$(stat -f '%d:%i %z' <&3 2>/dev/null || stat -Lc '%d:%i %s' /dev/stdin <&3)
id=\${info% *}; size=\${info##* }; off=$3
if [ "$id" != "$2" ] || [ "$size" -lt "$off" ]; then off=0; fi
printf '%s %s %s\\n' "$id" "$size" "$off"
count=$((size-off))
if [ "$count" -gt "$4" ]; then count=$4; fi
if [ "$count" -gt 0 ]; then tail -c +$((off+1)) <&3 | head -c "$count"; fi`;

// 列出每场合奏的目录和 ensemble.json（压成一行）。
const LIST_SH = 'for d in "$1"/*/; do f="${d}ensemble.json"; [ -f "$f" ] && { printf "%s\\t" "${d%/}"; tr -d "\\n" < "$f"; echo; }; done; exit 0';

// 帖子开头的标记（或 kind）→ [小标签文字, 颜色名]。accept、dismiss 不画小标签，画成一行事件。
const TAGS = {
  done: "accent", checkpoint: "working", blocked: "blocked", stall: "warn",
  returned: "warn", return: "warn", brief: "muted", land: "done",
  context: "warn", handoff_request: "muted", handoff: "accent",
};
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;

const STR = {
  zh: {
    justNow: "刚刚", minAgo: (n) => `${n} 分钟前`, hourAgo: (n) => `${n} 小时前`, dayAgo: (n) => `${n} 天前`,
    dayLabel: (m, d) => `${m} 月 ${d} 日`,
    tags: { done: "做完了", checkpoint: "阶段进展", blocked: "需要人决定", stall: "没人在动", returned: "退回修改", return: "退回修改", brief: "新任务", land: "已合入",
      context: "对话偏长", handoff_request: "请写交接说明", handoff: "交接说明" },
    ensemble: "合奏", ended: "已结束",
    headRight: (n, m, k) => `${n} 位成员在场，${m} 位在工作 · 看板共 ${k} 条`,
    headRightEnded: (n, k) => `共 ${n} 位成员参加 · 看板共 ${k} 条`,
    scope: ["用户原话", "完成标准", "不做的部分"],
    scopeAge: (age) => `范围更新 · ${age}`,
    scopePending: (q) => `不做的部分 · 待你确认 ${q}`,
    scopePendingTip: (q, v) => `指挥提议不做：${v}\n你同意之前它不生效，成员按你的原话做。在上方回答 ${q}。`,
    headRightNarrow: (k) => `看板共 ${k} 条`,
    staleRead: (n) => `读不到最新的记录，下面是 ${n} 分钟前的`,
    refs: "交付清单", moreRefs: "显示更多", noTask: "未关联任务", visit: "打开网址",
    mark: "标为已读", localOnly: "进度仅在本窗口有效", dismissChanges: "收起",
    since: c => `上次标记后，新增交付 ${c.done} · 通过 ${c.accept} · 退回 ${c.return} · 范围变更 ${c.scope} · 仍待回答 ${c.questions}`,
    find: "搜索", findHint: "输入文字或 #序号，按回车", prevHit: "上一处", nextHit: "下一处", back: "返回", noHits: "没有找到", briefLink: "说明", reportLink: "交付",
    loadingHistory: "正在读取历史帖子", incomplete: "帖子记录不完整",
    missing: "这场合奏的记录已经不在了，下面是最后一次读到的",
    allTitle: "全部合奏", allTip: "查看本机所有进行中合奏的待处理事项", allBack: "返回看板", allBoard: "去看板",
    allFailed: "刷新失败，已有内容可能已过时", allLoading: "正在读取全部合奏…", allEmpty: "没有待处理的事",
    allUnreadable: "无法读取这场合奏的状态", allPartial: "无法核实部分终端状态", allShare: "分享正在等指挥补写文案", allUnknown: "时间未知",
    waitingTitle: (n) => `等你处理的事 ${n}`,
    asked: (name, q, age) => `${name} 问你（${q}${age ? `，${age}` : ""}）`,
    askedLine: (name, q, first) => `${name} 问你（${q}）：${first}`,
    answerBtn: "回答", placeholder: "写下你的回答……", send: "发送",
    currentAnswer: (a) => `当前回答：${a}`, uncertain: "尚未确认结果，请核对后再操作。",
    exitCode: (c) => `退出码 ${c}`,
    dialogs: { trust: "确认目录信任", update: "选择是否更新", permission: "确认权限", question: "回答问题", unknown: "等待输入，类型未知" }, openTerminal: "去它的终端",
    more: (n) => `还有 ${n} 件`, less: "收起",
    handTitle: (n) => `指挥手上的事 ${n}`, markAll: "都看过了",
    aMember: "成员",
    doneLine: (name, id) => `${name} 说 ${id} 做完了，等指挥检查`,
    decideLine: (name, first) => `${name} 有件事需要人来决定：${first}`,
    stallLine: (first) => `场记发现大家都停下了：${first}`,
    answeredLine: (q, first, asker) => `你答了 ${q}：${first}，${asker} 还没接着做`,
    answeredChat: (q, first, via, asker) => `你在对话里答了 ${q}：${first}（${via} 记下的），${asker} 还没接着做`,
    changeAnswer: "改答案", sending: "正在送出", seenFold: (n) => `看过的 ${n}`,
    handTip: (text) => `${text}。点一下，跳到那条帖子`,
    membersTitle: (n) => `成员 ${n}`, conductorTag: "指挥", noPosts: "还没发言",
    noConductor: "这场合奏没有指挥",
    membersPresent: (n) => `${n} 位成员仍在场`,
    recoverConductor: (cwd) => `接任：在 ${cwd} 启动一个 agent，运行合奏命令（ens new）。`,
    endWithoutConductor: (id) => `用户可运行 ens end --user --dismiss-all -e ${id} 结束这场合奏。`,
    conductorBack: "场记：已有指挥接任",
    unreadForIt: (n) => `有 ${n} 条点名它的帖子还没看`, readAll: "看板上的帖子都看过了", noTask: "还没有任务",
    trustTitle: (n) => `${n} 还没开始干活：它在问要不要信任这个目录`,
    trustYes: "信任并继续", trustNo: "不信任", trustNoAgain: (n) => `再点一次：${n} 会退出`, trustTerm: "也可以去它的终端自己选",
    trustWsCwd: "这场合奏的工作目录", trustWsTree: "ens 为它建的独立工作区", trustOther: "其他目录",
    trustSending: (n) => `正在替 ${n} 确认信任……`,
    trustEvent: (n, d, auto) => auto ? `ens 为 ${n} 自动确认信任本场工作目录 ${d}` : `你让 ${n} 信任了 ${d}`, trustRefuseTerm: "要拒绝，请去它的终端自己选",
    workingOn: (n, first) => `在处理 #${n}：${first}`, working: "正在工作",
    justFinished: "刚做完这一轮，等有人点它的名", idle: "歇着，等有人点它的名",
    termClosed: "它的终端已经关了", noReport: "这个程序不报告自己在不在工作",
    lastPost: (n) => `最后一次发言在 #${n}`, neverPosted: "没有发过言",
    unreadChip: (n) => `${n} 条没看`, leftFold: (n) => `已离场 ${n}`,
    leftRow: (n) => `已离场，最后一次发言在 #${n}`, left: "已离场",
    noMembers: "还没有成员入场。指挥请人加入后，他们会出现在这里。",
    cardTip: (name) => `点一下，在这里弹出 ${name} 的终端`,
    hoverFind: () => "只看和它有关的帖子", hoverTerm: "到它所在的 tab",
    board: "看板", boardFiltered: (m, k) => `看板 ${m} / ${k} 条`,
    onlyMember: (name) => `只看和 ${name} 有关的`, onlyTask: (id) => `只看 ${id} 的`, onlyNeeds: "只看等你处理的事",
    everyone: "所有人", you: "你",
    qTag: (q) => `问你 ${q}`, qAnsweredTag: (q) => `问过你 ${q} · 已回答`, qWithdrawnTag: (q) => `问过你 ${q} · 已撤回`, aTag: (q) => `回答 ${q}`,
    options: (list) => `可选：${list.join(" ／ ")}`, viaNote: (v) => `${v} 在对话里记下的`,
    enterEvent: (name, task) => `${name} 入场${task ? `，负责 ${task}` : ""}`,
    passEvent: (label) => `${label} 通过了指挥的检查`, leaveEvent: (name) => `${name} 离场`,
    fine: "曲终 · 合奏已结束",
    showAll: (n) => `显示全部（共 ${n} 行）`, showFull: "显示全文",
    older: (n) => `显示更早的帖子（还有 ${n} 条）`, newPosts: (n) => `↓ ${n} 条新帖子`, latest: "↓ 回到最新一条",
    noMatch: "这个筛选下没有帖子。", nothingForYou: "现在没有等你处理的事。",
    stageTitle: "台上还没有人", stageHint: "指挥派出第一个任务后，成员和帖子会出现在这里。",
    endedNote: "这场合奏结束了，上面是完整的记录。",
    unreadTip: (n) => `${n} 还没看这条`,
    scribeTip: "场记是一段自动检查的脚本：大家都停下、又没人收尾时，它会提醒指挥",
    scoreOptions: ["室内乐配乐", "Lo-fi 配乐", "弹幕（无配乐）"], plainTip: "用已有文案立即导出弹幕版，不上传。",
    scoreTip: "配乐服务会收到旋律和风格，配图服务会收到风格和当天的意象。可能收费，复用免费。",
    scoring: "正在等待文案、配乐和封面…",
    shareAsk: "已请指挥补写分享文案", shareWaiting: "正在准备分享，最多等指挥两分钟…",
    sharing: "导出中…", scoreChecking: "正在查询配乐配置和报价…",
    shareScoreTip: "点击导出室内乐配乐版，保存到下载文件夹。", sharePlainTip: "点击导出弹幕版，保存到下载文件夹。缺文案时先请指挥补写。不上传。",
    sharePickerTip: "右键或长按可选择版本。", scoreEstimate: (cost, currency, seconds) => `服务预计收费 ${cost} ${currency}，等待约 ${seconds} 秒。`,
    scoreExportTimeout: "配乐导出超时，已改为弹幕导出。", shareError: "导出或显示失败",
    tasks: "任务", playing: "正在演奏…", playTip: "演奏这行谱（每个任务一个音）", pickTitle: "用哪种乐器演奏", instrument: { harp: "竖琴", piano: "钢琴", celesta: "钢片琴", musicbox: "八音盒", vibes: "颤音琴", marimba: "马林巴", guitar: "吉他", flute: "长笛" }, passedOf: (a, n) => `已通过 ${a}/${n}`, unassigned: "没人接",
    waitsFor: (ids) => `要等 ${ids.join("、")} 先完成`, passedFold: (n) => `已通过 ${n}`, droppedFold: (n) => `已作废 ${n}`, taskListFold: (n) => `任务列表 ${n}`,
    noTasks: "还没有任务。",
    state: { open: "还没人接", claimed: "正在做", reported: "做完了，等指挥检查", accepted: "已通过", returned: "退回修改", dropped: "已作废" },
    rowToCheck: "等指挥检查",
    sentence: (k, who) => `${k.id} ${k.title}：` + ({ open: "还没人接", claimed: `${who} 正在做`, reported: `${who} 做完了，等指挥检查`,
      accepted: "已通过指挥的检查", returned: `指挥退回给 ${who} 修改`, dropped: "指挥作废了，不用再做" }[k.state] ?? k.state),
    taskTip: (sentence, n) => `${sentence}。点一下，只看它的 ${n} 条帖子`,
    legend: { open: "没人接", claimed: "正在做", reported: "待检查", accepted: "已通过", returned: "退回" },
    legendTip: (state, n) => `${state}：${n} 项`,
    staffBlockTip: (n) => `已通过 ${n} 项，点开看清单`, staffOpenTip: (n) => `还没人接 ${n} 项，点开看清单`, staffTimes: (n) => `×${n}`, staffPageMore: (n) => `再看 ${n} 条`,
    colTip: (list, who) => `${list.join("；")}。` + (who ? `点一下，只看 ${who} 的帖子` : ""),
    tabBoard: "看板", tabMembers: "成员", tabTasks: "任务",
    noEnsembleTitle: "现在没有进行中的合奏", noEnsembleHint: "在指挥的终端里运行 ens new 开一场，这里会自己出现。",
    notFoundTitle: "找不到这场合奏", notFoundHint: (id) => `编号 ${id} 的记录已经不在了，可以关掉这个 tab。`,
    readError: (msg) => `读取合奏记录时出错：${msg}`,
    statusQuestions: (n) => `${n} 个问题等你回答`, statusApproval: (n) => `${n} 位在等你处理`,
    statusNormal: (n, m) => `合奏：${n} 位成员，${m} 位在工作`, statusUnread: (k) => `指挥有 ${k} 条没看`,
    statusMore: (n) => `另有 ${n} 场`, statusTip: "打开合奏看板", tabName: (title) => `合奏 · ${title}`,
    // 对话长度（context.json）和换人
    num: (n) => n >= 10000 ? `${n >= 100000 ? Math.round(n / 10000) : Math.round(n / 1000) / 10} 万` : String(n),
    ctxLen: (s) => `对话长度 ${s}`, ctxLong: "偏长，可以考虑换人", ctxTooLong: "很长，最好现在换人",
    ctxTip: (name, s, calls, comps, at, limit, limit2) => `${name} 的对话现在约 ${s}，调用过 ${calls} 次模型，自动缩短过 ${comps} 次${at ? `（${at}量的）` : ""}。` +
      "对话越长，它每次回答要带上的旧内容越多：可能有帮助，也可能干扰它。" +
      (limit ? `超过第一道提醒线（${limit}）后，场记在它交付任务时提醒指挥` + (limit2 ? `；超过第二道（${limit2}）时马上提醒，再往上它会自动缩短对话、丢掉细节` : "") + "。换不换人由指挥决定。" : ""),
    ctxUnknownTip: (name) => `读不到 ${name} 的对话长度：只有用 ens 内置的简写（claude、codex、agy、pi、grok）入场、并且找到了它的会话记录时才读得到。`,
    ctxPost: (name, s, limit) => `${name} 的对话长度到了 ${s}，超过了提醒线（${limit}）。换不换人由指挥决定。`,
    ctxPost2: (name, s, limit) => `${name} 的对话长度到了 ${s}，超过了第二道提醒线（${limit}），再往上会自动缩短、丢掉细节。换不换人由指挥决定。`,
    ctxHand: (name, s, second) => second ? `场记提醒：${name} 的对话很长（${s}），最好现在换人` : `场记提醒：${name} 的对话偏长（${s}），换不换人由指挥决定`,
    limitsEvent: (key, from, to, second) => `${key} 的${second ? "第二道" : ""}提醒线改了：${from} → ${to}`,
    limitsTip: (a, b, c, d, why) => `第一道线 ${a} → ${b}，第二道线 ${c} → ${d}。${why ? `原因：${why}。` : ""}ens 不会自己改线。`,
    handoffAsk: (who, name) => `${who} 请 ${name} 写一份交接说明。换人后，新成员只带着任务说明和这份交接说明接手，不带之前的对话。`,
    writingHandoff: (n) => `在写交接说明（#${n}）`,
    rotateEvent: (name, from, to, note) => `${name} 换了一位新成员接着做${from && to ? `（${from === to ? to : `${from} → ${to}`}）` : ""}` + (note ? `，交接说明在 #${note}` : "，没有交接说明"),
    rotateTip: "点一下，跳到交接说明",
    showOriginal: "显示原文",
  },
  en: {
    justNow: "just now", minAgo: (n) => `${n} min ago`, hourAgo: (n) => `${n} h ago`, dayAgo: (n) => `${n} d ago`,
    dayLabel: (m, d) => `${MONTHS[m - 1]} ${d}`,
    tags: { done: "Done", checkpoint: "Progress", blocked: "Needs a decision", stall: "Stalled", returned: "Sent back", return: "Sent back", brief: "New task", land: "Merged",
      context: "Long conversation", handoff_request: "Handoff note requested", handoff: "Handoff note" },
    ensemble: "Ensemble", ended: "Ended",
    headRight: (n, m, k) => `${plural(n, "member", "members")} here, ${m} working · ${plural(k, "post", "posts")}`,
    headRightEnded: (n, k) => `${plural(n, "member", "members")} took part · ${plural(k, "post", "posts")}`,
    scope: ["User request", "Done when", "Left out"],
    scopeAge: (age) => `Scope set ${age}`,
    scopePending: (q) => `Left out · proposed (${q})`,
    scopePendingTip: (q, v) => `The conductor proposes to leave out: ${v}\nUntil you agree it is not in force, and members follow your request. Answer ${q} above.`,
    headRightNarrow: (k) => plural(k, "post", "posts"),
    staleRead: (n) => `Can't read the latest records. Showing what was here ${n} min ago.`,
    refs: "References", moreRefs: "Show more", noTask: "No task", visit: "Open URL",
    mark: "Mark caught up", localOnly: "Progress saved in this window only", dismissChanges: "Dismiss",
    since: c => `Since your mark · Reports ${c.done} · Accepted ${c.accept} · Returned ${c.return} · Scope changes ${c.scope} · Still open ${c.questions}`,
    find: "Search", findHint: "Text or #number, then Enter", prevHit: "Prev", nextHit: "Next", back: "Back", noHits: "No results", briefLink: "Brief", reportLink: "Report",
    loadingHistory: "Reading post history", incomplete: "Post history incomplete",
    missing: "This ensemble's records are gone. Showing the last copy read.",
    allTitle: "All ensembles", allTip: "See pending items in all open ensembles on this machine", allBack: "Back to board", allBoard: "Go to board",
    allFailed: "Refresh failed. Previous results may be out of date.", allLoading: "Reading open ensembles…", allEmpty: "Nothing pending",
    allUnreadable: "Could not read this ensemble", allPartial: "Some terminal states are unavailable", allShare: "Waiting for share captions", allUnknown: "Age unknown",
    waitingTitle: (n) => `Waiting for you · ${n}`,
    asked: (name, q, age) => `${name} asked you (${q}${age ? `, ${age}` : ""})`,
    askedLine: (name, q, first) => `${name} asked you (${q}): ${first}`,
    answerBtn: "Answer", placeholder: "Type your answer…", send: "Send",
    currentAnswer: (a) => `Current answer: ${a}`, uncertain: "Result unconfirmed. Check before acting again.",
    exitCode: (c) => `exit code ${c}`,
    dialogs: { trust: "Folder trust", update: "Update available", permission: "Permission request", question: "Question", unknown: "Waiting for input" }, openTerminal: "Open its terminal",
    more: (n) => `${n} more`, less: "Show less",
    handTitle: (n) => `With the conductor · ${n}`, markAll: "Mark all as seen",
    aMember: "A member",
    doneLine: (name, id) => `${name} says ${id} is done. The conductor hasn't checked it yet.`,
    decideLine: (name, first) => `${name} needs a decision: ${first}`,
    stallLine: (first) => `The Scribe found everyone stopped: ${first}`,
    answeredLine: (q, first, asker) => `You answered ${q}: ${first}. ${asker === "conductor" ? "The conductor" : asker} hasn't picked it up yet.`,
    answeredChat: (q, first, via, asker) => `You answered ${q} in chat: ${first} (recorded by ${via}). ${asker === "conductor" ? "The conductor" : asker} hasn't picked it up yet.`,
    changeAnswer: "Change answer", sending: "Sending…", seenFold: (n) => `Seen · ${n}`,
    handTip: (text) => `${text} Click to jump to that post.`,
    membersTitle: (n) => `Members · ${n}`, conductorTag: "conductor", noPosts: "No posts yet",
    noConductor: "This ensemble has no conductor",
    membersPresent: (n) => `Members still present: ${n}`,
    recoverConductor: (cwd) => `Take over by starting an agent in ${cwd} and running the Ensemble command (ens new).`,
    endWithoutConductor: (id) => `The user can end it with ens end --user --dismiss-all -e ${id}.`,
    conductorBack: "Scribe: A conductor is back",
    unreadForIt: (n) => `${plural(n, "post", "posts")} for it ${n === 1 ? "is" : "are"} unread`, readAll: "Has read everything on the board", noTask: "No task yet",
    trustTitle: (n) => `${n} hasn't started yet: it's asking whether to trust this folder`,
    trustYes: "Trust and continue", trustNo: "Don't trust", trustNoAgain: (n) => `Click again: ${n} will quit`, trustTerm: "Or choose in its terminal",
    trustWsCwd: "this ensemble's working folder", trustWsTree: "the separate workspace ens made for it", trustOther: "another folder",
    trustSending: (n) => `Confirming trust for ${n}...`,
    trustEvent: (n, d, auto) => auto ? `ens automatically trusted the ensemble workspace ${d} for ${n}` : `You let ${n} trust ${d}`, trustRefuseTerm: "To refuse, choose in its terminal",
    workingOn: (n, first) => `Working on #${n}: ${first}`, working: "Working",
    justFinished: "Just finished a turn, waiting to be called on", idle: "Idle, waiting to be called on",
    termClosed: "Its terminal has closed", noReport: "This program doesn't report whether it's working",
    lastPost: (n) => `Last post: #${n}`, neverPosted: "Never posted",
    unreadChip: (n) => `${n} unread`, leftFold: (n) => `Left · ${n}`,
    leftRow: (n) => `Left. Last post: #${n}`, left: "Left",
    noMembers: "No members yet. They'll show up here once the conductor adds them.",
    cardTip: (name) => `Click to open ${name}'s terminal here`,
    hoverFind: (name) => `Show only posts involving ${name}`, hoverTerm: "Go to its tab",
    board: "Board", boardFiltered: (m, k) => `Board · ${m} of ${plural(k, "post", "posts")}`,
    onlyMember: (name) => `Only ${name}`, onlyTask: (id) => `Only ${id}`, onlyNeeds: "Only what's waiting for you",
    everyone: "everyone", you: "you",
    qTag: (q) => `Question ${q}`, qAnsweredTag: (q) => `Question ${q} · answered`, qWithdrawnTag: (q) => `Question ${q} · withdrawn`, aTag: (q) => `Answer ${q}`,
    options: (list) => `Options: ${list.join(" / ")}`, viaNote: (v) => `Recorded from chat by ${v}`,
    enterEvent: (name, task) => `${name} joined${task ? ` to work on ${task}` : ""}`,
    passEvent: (label) => `${label} passed the conductor's check`, leaveEvent: (name) => `${name} left`,
    fine: "Fine · the ensemble has ended",
    showAll: (n) => `Show all (${plural(n, "line", "lines")})`, showFull: "Show full post",
    older: (n) => `Show earlier posts (${n} more)`, newPosts: (n) => `↓ ${plural(n, "new post", "new posts")}`, latest: "↓ Jump to latest",
    noMatch: "No posts match this filter.", nothingForYou: "Nothing is waiting for you right now.",
    stageTitle: "The stage is empty", stageHint: "Members and posts will show up here once the conductor hands out the first task.",
    endedNote: "This ensemble has ended. The full record is above.",
    unreadTip: (n) => `${n} hasn't read this yet`,
    scribeTip: "The Scribe is a script, not an agent. When everyone has stopped and nobody has wrapped up, it reminds the conductor.",
    scoreOptions: ["Chamber score", "Lo-fi score", "Danmaku (no score)"], plainTip: "Save the danmaku video now with existing captions. No upload.",
    scoreTip: "The provider receives the melody and style for music, style and daily motif for art. Charges may apply. Free on reuse.",
    scoring: "Waiting for captions, music and artwork…",
    shareAsk: "Asked the conductor to finish share captions", shareWaiting: "Preparing to share. Waiting up to two minutes for the conductor…",
    sharing: "Saving…", scoreChecking: "Checking scoring availability and price…",
    shareScoreTip: "Click to save a chamber-scored video to Downloads.", sharePlainTip: "Click to save a danmaku video to Downloads. Ask the conductor for missing captions. No upload.",
    sharePickerTip: "Hold or right-click to choose a version.", scoreEstimate: (cost, currency, seconds) => `Provider estimate: ${cost} ${currency}, about ${seconds} seconds.`,
    scoreExportTimeout: "The scored export timed out. Saved the danmaku export.", shareError: "Could not save or reveal files",
    tasks: "Tasks", playing: "Playing…", playTip: "Play this staff (one note per task)", pickTitle: "Instrument to play with", instrument: { harp: "Harp", piano: "Piano", celesta: "Celesta", musicbox: "Music box", vibes: "Vibraphone", marimba: "Marimba", guitar: "Guitar", flute: "Flute" }, passedOf: (a, n) => `${a}/${n} passed`, unassigned: "Unassigned",
    waitsFor: (ids) => `Waits for ${ids.join(", ")}`, passedFold: (n) => `Passed · ${n}`, droppedFold: (n) => `Dropped · ${n}`, taskListFold: (n) => `Task list · ${n}`,
    noTasks: "No tasks yet.",
    state: { open: "Not started", claimed: "In progress", reported: "Done, waiting for the conductor's check", accepted: "Passed", returned: "Sent back", dropped: "Dropped" },
    rowToCheck: "To check",
    sentence: (k, who) => `${k.id} ${k.title}: ` + ({ open: "nobody has taken it yet", claimed: `${who} is working on it`,
      reported: `${who} says it's done; the conductor hasn't checked it yet`, accepted: "passed the conductor's check",
      returned: `the conductor sent it back to ${who}`, dropped: "the conductor dropped it; nobody needs to do it" }[k.state] ?? k.state),
    taskTip: (sentence, n) => `${sentence}. Click to show only its ${plural(n, "post", "posts")}`,
    legend: { open: "Not started", claimed: "Doing", reported: "To check", accepted: "Passed", returned: "Sent back" },
    legendTip: (state, n) => `${state}: ${n}`,
    staffBlockTip: (n) => `${n} passed. Click to see the list`, staffOpenTip: (n) => `${n} not started. Click to see the list`, staffTimes: (n) => `×${n}`, staffPageMore: (n) => `Show ${n} more`,
    colTip: (list, who) => `${list.join("; ")}.` + (who ? ` Click to show only ${who}'s posts` : ""),
    tabBoard: "Board", tabMembers: "Members", tabTasks: "Tasks",
    noEnsembleTitle: "No ensemble is running", noEnsembleHint: "Run ens new in the conductor's terminal to start one. It will show up here by itself.",
    notFoundTitle: "Can't find this ensemble", notFoundHint: (id) => `The records for ${id} are gone. You can close this tab.`,
    readError: (msg) => `Couldn't read the records: ${msg}`,
    statusQuestions: (n) => plural(n, "question", "questions") + " for you", statusApproval: (n) => `${n} ${n === 1 ? "needs" : "need"} your input`,
    statusNormal: (n, m) => `Ensemble: ${plural(n, "member", "members")}, ${m} working`, statusUnread: (k) => `Conductor has ${k} unread`,
    statusMore: (n) => `${plural(n, "more ensemble", "more ensembles")}`, statusTip: "Open the ensemble board", tabName: (title) => `Ensemble · ${title}`,
    // Conversation length (context.json) and replacing a member
    num: (n) => n >= 1e6 ? `${Math.round(n / 1e5) / 10}M` : n >= 1000 ? `${n >= 1e5 ? Math.round(n / 1000) : Math.round(n / 100) / 10}k` : String(n),
    ctxLen: (s) => `Conversation length ${s}`, ctxLong: "long; consider replacing it", ctxTooLong: "very long; best replaced now",
    ctxTip: (name, s, calls, comps, at, limit, limit2) => `${name}'s conversation is about ${s} long, after ${plural(calls, "model call", "model calls")} and ${plural(comps, "automatic shortening", "automatic shortenings")}${at ? ` (measured ${at})` : ""}. ` +
      "The longer it gets, the more old material goes into every reply. That can help, or it can get in the way." +
      (limit ? ` Above the first reminder line (${limit}) the Scribe reminds the conductor when it delivers a task` + (limit2 ? `; above the second (${limit2}) right away, since beyond it the program shortens the conversation by itself and loses detail` : "") + ". The conductor decides whether to replace it." : ""),
    ctxUnknownTip: (name) => `Can't read ${name}'s conversation length. It is only known for members added with a built-in shorthand (claude, codex, agy, pi, grok) whose session record was found.`,
    ctxPost: (name, s, limit) => `${name}'s conversation has reached ${s}, past the reminder line (${limit}). The conductor decides whether to replace it.`,
    ctxPost2: (name, s, limit) => `${name}'s conversation has reached ${s}, past the second reminder line (${limit}). Beyond it the program shortens the conversation by itself and loses detail. The conductor decides whether to replace it.`,
    ctxHand: (name, s, second) => second ? `The Scribe says ${name}'s conversation is very long (${s}). Best replaced now.` : `The Scribe says ${name}'s conversation is long (${s}). The conductor decides whether to replace it.`,
    limitsEvent: (key, from, to, second) => `The ${second ? "second " : ""}reminder line for ${key} changed: ${from} → ${to}`,
    limitsTip: (a, b, c, d, why) => `First line ${a} → ${b}, second line ${c} → ${d}.${why ? ` Reason: ${why}.` : ""} ens never changes lines by itself.`,
    handoffAsk: (who, name) => `${who === "conductor" ? "The conductor" : who} asked ${name} for a handoff note. A replacement starts from the task brief and this note only, without the old conversation.`,
    writingHandoff: (n) => `Writing a handoff note (#${n})`,
    rotateEvent: (name, from, to, note) => `${name} was replaced by a new member${from && to ? ` (${from === to ? to : `${from} → ${to}`})` : ""}.` + (note ? ` Handoff note: #${note}` : " No handoff note."),
    rotateTip: "Click to jump to the handoff note",
    showOriginal: "Show original message",
  },
};
let W = STR.zh; // 现在正在画的这一场的文字，render 和点击处理一开始设


const LEADING_TAG = /^\s*(?:@[A-Za-z0-9_-]+[\s,，:：]*)*\[([a-z]+)\]/;
const LEADING = /^\s*(?:@[A-Za-z0-9_-]+[\s,，:：]*)*(?:\[[a-z]+\])?\s*/;


function utf8Len(s) {
  let n = 0;
  for (const ch of s) {
    const c = ch.codePointAt(0);
    n += c < 0x80 ? 1 : c < 0x800 ? 2 : c < 0x10000 ? 3 : 4;
  }
  return n;
}

function parseJson(text, fallback) {
  try { return text ? JSON.parse(text) : fallback; } catch { return fallback; }
}

// 折叠：取前 limit 行、最多 chars 个字。截断点落在代码里（行内代码或代码块）时退到这段代码之前，再加「……」。
function foldText(body, limit, chars) {
  let keep = body.split("\n").slice(0, limit).join("\n");
  if (keep.length > chars) keep = keep.slice(0, chars);
  if (keep.length >= body.length) return body;
  const fences = [...keep.matchAll(/```/g)];
  if (fences.length % 2) keep = keep.slice(0, fences[fences.length - 1].index);
  else {
    const plain = keep.replace(/```[\s\S]*?```/g, (m) => " ".repeat(m.length));
    const ticks = [...plain.matchAll(/`/g)];
    if (ticks.length % 2) keep = keep.slice(0, ticks[ticks.length - 1].index);
  }
  return keep.trimEnd() + "……";
}

// 一帧里每条帖子要问好几次（事件行、小标签、折叠行数、提示区），正则在这个引擎里不便宜：按帖子对象记住结果。帖子对象读进来后不再修改
const TAG_MEMO = new WeakMap();
function tagOf(p) {
  if (TAG_MEMO.has(p)) return TAG_MEMO.get(p);
  const m = LEADING_TAG.exec(p.text ?? "");
  const tag = m?.[1] ?? p.kind ?? null;
  TAG_MEMO.set(p, tag);
  return tag;
}

// "2026-12-13 15:10:00"（本地时间）→ Date；读不出来是 null
function parseTime(time) {
  if (time instanceof Date) return time;
  const d = new Date(String(time ?? "").replace(" ", "T"));
  return Number.isNaN(d.getTime()) ? null : d;
}

// 相对时间。画的时候算，所以要等下一次重画（有 30 秒一次的刷新）才会更新。
function ago(time) {
  const d = parseTime(time);
  if (!d) return "";
  const s = Math.max(0, (Date.now() - d.getTime()) / 1000);
  if (s < 45) return W.justNow;
  if (s < 3600) return W.minAgo(Math.round(s / 60));
  if (s < 86400) return W.hourAgo(Math.round(s / 3600));
  return W.dayAgo(Math.round(s / 86400));
}

// 相对时间的写法：<1m、5m、2h、1d
function ageShort(time) {
  const d = parseTime(time);
  if (!d) return "";
  const m = Math.floor(Math.max(0, Date.now() - d.getTime()) / 60000);
  if (m < 1) return "<1m";
  if (m < 60) return `${m}m`;
  const h = Math.floor(m / 60);
  return h < 24 ? `${h}h` : `${Math.floor(h / 24)}d`;
}

function clock(time) {
  return String(time ?? "").slice(11, 16);
}

// 一小时内写相对时间，更早写 HH:MM（日期由分隔条交代）
function relOrClock(time) {
  const d = parseTime(time);
  return d && Date.now() - d.getTime() < 3600000 ? ago(d) : clock(time);
}

function dayLabel(day) {
  const m = /^\d{4}-(\d{2})-(\d{2})$/.exec(day);
  return m ? W.dayLabel(Number(m[1]), Number(m[2])) : day;
}

// 去掉帖子开头已经画在帖子头上的点名和标记
function stripLead(text) {
  return String(text ?? "").replace(LEADING, "").trim();
}

// 场记的 [context] 提醒（src/ensemble/messages.py 的 ctx_reminder）：读出成员名、对话长度和提醒线。格式对不上时是 null，帖子照原文画。
const CTX_ZH = /^(\S+?) 的对话已有约 (\d+) token.*?超过了 (\d+)/s;
const CTX_EN = /^(\S+?)[’']s conversation now holds about (\d+) tokens.*?over (\d+)/s;
const CTX_SECOND = /超过了 \d+，到了窗口的|over \d+, \d+% of its window/; // 第二道线的提醒（ctx_reminder2）在线的数值后面多这一句
function contextNote(p) {
  const text = stripLead(p.text);
  const m = CTX_ZH.exec(text) ?? CTX_EN.exec(text);
  return m ? { name: m[1], tokens: Number(m[2]), limit: Number(m[3]), second: CTX_SECOND.test(text) } : null;
}

// 提醒线变了的记录（kind 为 limits，messages.py 的 limits_changed）：读出「程序:模型」、两道线的新旧值和原因。读不出时是 null，画原文第一行
const LIMITS_ZH = /^(\S+) 的提醒线变了：第一道线 (.+?) → (.+?)，第二道线 (.+?) → (.+?)。原因：(.+?)。/s;
const LIMITS_EN = /^The reminder lines for (\S+) changed: first line (.+?) → (.+?), second line (.+?) → (.+?)\. Reason: (.+?)\. /s;
function limitsNote(p) {
  const text = stripLead(p.text);
  const m = LIMITS_ZH.exec(text) ?? LIMITS_EN.exec(text);
  return m ? { key: m[1], a: m[2], b: m[3], c: m[4], d: m[5], why: m[6] } : null;
}

// 换人记录（kind 为 rotate，messages.py 的 rotate_note）：「parser 换人：claude opus/high → claude sonnet/high；交接说明 #41」
const ROTATE_ZH = /^(\S+) 换人：(.+?) → (.+?)；交接说明 (.+)$/;
const ROTATE_EN = /^(\S+) rotated: (.+?) -> (.+?); handoff note (.+)$/;
function rotateNote(p) {
  const text = stripLead(p.text);
  const m = ROTATE_ZH.exec(text) ?? ROTATE_EN.exec(text);
  const note = m && /^#(\d+)$/.exec(m[4].trim());
  return { name: p.member ?? m?.[1] ?? "", from: m?.[2] ?? "", to: m?.[3] ?? "", note: note ? Number(note[1]) : null, parsed: Boolean(m) };
}

// 只认交付文本里的明确目标。保留原路径，不检查文件是否存在，也不推算工作目录。
function deliveredTargets(text) {
  const targets = new Set();
  const prose = String(text ?? "").replace(/^[ \t]*`{3}[\s\S]*?(?:^[ \t]*`{3}|(?![\s\S]))|^[ \t]*~{3}[\s\S]*?(?:^[ \t]*~{3}|(?![\s\S]))/gm, " ");
  const tokens = /`([^`\n]+)`|(?:^|[\s(<（【，。；、：])((?:https?:\/\/|(?:~|\.{1,2})?\/(?!\/))[^\s<>`"'，。；、！？【】（）]+|[a-f\d]{7,40}\b)/gi;
  for (const m of prose.matchAll(tokens)) {
    const value = m[1] ?? m[2].replace(/[.,;!?)\]}]+$/, "");
    if (/^https?:\/\/[^/\s?#]+[^\s]*$/i.test(value) || /^(?:~|\.{1,2})?\/(?!\/).+/.test(value) ||
        (/^[a-f\d]{7,40}$/i.test(value) && (/[a-f]/i.test(value) || /(?:commit|提交)\s*$/i.test(prose.slice(0, m.index))))) targets.add(value);
  }
  return [...targets];
}

// 动态只留最近的帖子。点名只记序号，任务和提醒只留仍可操作的原帖。
class BoardHistory {
  constructor(id) {
    this.id = id;
    this.offset = 0;
    this.pages = []; // 已读的完整行在文件中的位置，不另存正文
    this.posts = [];
    this.mentions = new Map();
    this.references = [];
    this.changes = [];
    this.questions = new Map();
    this.lastBy = new Map();
    this.reports = new Map();
    this.blocked = new Map();
    this.context = new Map();
    this.stall = null;
  }

  append(batch) {
    let seq = this.posts.at(-1)?.seq ?? 0;
    for (const p of batch) {
      if (p.seq !== seq + 1) this.gap = true;
      seq = p.seq;
      this.lastBy.set(p.agent, p.seq);
      for (const name of p.mentions ?? []) {
        if (!this.mentions.has(name)) this.mentions.set(name, []);
        this.mentions.get(name).push(p.seq);
        if (p.agent === "conductor") this.blocked.delete(name);
      }
      if (p.kind === "question") this.questions.set(p.q, { p, last: null });
      if (p.kind === "answer" && this.questions.has(p.q)) this.questions.get(p.q).last = p;
      if (p.kind === "withdraw") this.questions.delete(p.q); // 「不做的部分」改了，ens 撤回原来的问题
      if (["done", "checkpoint", "handoff"].includes(tagOf(p))) {
        const targets = deliveredTargets(p.text);
        if (targets.length) this.references.push({ seq, task: p.task, agent: p.agent, mentions: p.mentions, targets });
      }
      if (p.task && p.agent !== "conductor" && tagOf(p) === "done") {
        this.reports.set(p.task, p);
        this.changes.push([p.seq, "done"]);
      }
      if (["accept", "return", "scope"].includes(p.kind)) this.changes.push([p.seq, p.kind]);
      if (p.kind === "accept" || p.kind === "return") this.reports.delete(p.task);
      if (p.kind === "handoff_request" || p.kind === "rotate") this.context.delete(p.member);
      if (isScribe(p.agent)) {
        if (tagOf(p) === "stall") this.stall = p;
        const note = tagOf(p) === "context" && contextNote(p);
        if (note) this.context.set(note.name, p);
      } else {
        this.stall = null;
        this.blocked.delete(p.agent);
        if (p.agent !== "conductor" && tagOf(p) === "blocked" && LEADING_TAG.test(p.text)) this.blocked.set(p.agent, p);
      }
    }
    if (batch.length) this.posts = this.posts.concat(batch).slice(-KEEP_POSTS);
  }
}

export default class EnsembleBoard extends View {
  init(_props, cx) {
    this.root = props()?.state_dir || `${home()}/.local/state/herdr-ensemble`;
    this.dir = null; // 当前显示的合奏的目录
    this.cands = []; // 进行中的合奏（状态栏要在里面按 space 挑）
    this.extra = 0; // 状态栏：当前 space 里还有几场进行中的
    this.loaded = false; // 第一次读完没有
    this.meta = null;
    this.members = {};
    this.tasks = [];
    this.posts = [];
    this.context = null; // context.json：{ limit, members: { 名字: { tokens, calls, compactions, measured_at } } }；文件不存在时是 null
    this.history = null;
    this.open = new Set(); // 展开了的帖子序号
    this.filter = null; // { kind: "member" | "task", value }
    this.size = { width: 1000, height: 700 };
    this.scroll = ScrollHandle.new();
    this.lookupScroll = ScrollHandle.new();
    this.refScroll = ScrollHandle.new();
    this.search = InputState.new();
    this.search.on("submit", (_, cx) => this.findPosts(this.search.value(), cx));
    this.search.on("change", (_, cx) => {
      if (this.lookup && this.search.value() !== this.lookup.query) {
        this.lookup = { query: this.search.value(), editing: true };
        cx.notify();
      }
    });
    this.toBottom = true; // 下一次画的时候滚到最新一条（第一次、换筛选、在底部时来了新帖子）
    this.highlight = null; // 跳转到的那条帖子
    this.error = null;
    this.missing = false; // 状态目录不在了
    this.dataAt = null; // 最后一次读到数据的时间
    this.fromSnapshot = false;
    this.lastSave = 0;
    this.voiceMap = {}; // 成员名 → 乐器编号（VOICES 里的下标）
    this.seen = new Set(); // 「指挥手上的事」里看过的件的 key（本地的，存 localStorage）
    this.showSeen = false;
    try { this.taskListOpen = localStorage.getItem("tasks.open") === "1"; } catch { this.taskListOpen = false; } // 左栏的任务列表是否展开
    this.onlyNeeds = false; // 「只看等我处理的事」（面板头的按钮通过 mod 命令切换）
    this.lastView = null; // 上次写进 shared 的概况（JSON 字符串），内容没变就不再写
    this.feedLimit = FEED_PAGE; // 现在画最新的多少条
    this.staffOpen = null; // 谱上展开的清单：acc（收进反复记号的已通过）或 open（收进反复记号的没人接）
    this.hoveredRow = null; // 鼠标停在谱上哪位成员正在奏的音符上（成员名），下面它的成员卡跟着高亮
    this.staffPage = 1; // 清单现在显示几页（每页 20 条）
    this.pendingTrust = {}; // 按卡片记录，换终端后旧请求不影响新卡片
    this.trustError = {};
    this.trustNoArmed = null; // 点过一次「不信任」的卡片
    this.pendingAnswers = {}; // 刚点了回答、还没在看板上看到的：{ 问题编号: { text, at } }
    this.tab = "feed"; // 窄窗口：现在显示哪一页
    this.envLang = "en"; // 没选中合奏时用的语言：ENSEMBLE_LANG、LC_ALL、LANG（在 Herdr 的环境里读一次）
    this.showAllAttention = false;
    this.showGone = false;
    this.showAccepted = false;
    this.showDropped = false;
    this.hovered = null; // 鼠标停在哪张成员卡上
    this.newCount = 0; // 不在底部时来了几条新帖子
    this.pendingJump = null; // 下一次画的时候要滚到的帖子序号
    // 回答问题：整个 tab 只有一个输入框，同一时间只展开一张问题卡
    this.editing = null; // 用户点了「回答」或「改答案」要展开的问题编号
    this.currentQ = null; // 现在展开的是哪个问题（render 里算出来，回车发送时用）
    this.drafts = {}; // 每个问题各自保留草稿和发送结果
    this.typing = false;
    this.frame = null; // 只在 render 期间存在：这一帧里复用的 agents()、terminals() 等（见 liveAgents）
    this.cache = null; // 只随数据变的派生结果（见 derived）
    // 输入框的占位文字建好就不能改，所以两种语言各建一个，画的时候按这场合奏的语言取
    const makeInput = (lang) => {
      const input = InputState.new({ placeholder: STR[lang].placeholder });
      input.on("submit", (_e, cx) => this.sendAnswer(this.currentQ, input.value(), cx, this.displayedAnswer));
      input.on("change", (_e, cx) => {
        const q = this.currentQ;
        if (q && input === this.answerInput && (input.value() || this.drafts[q])) {
          this.drafts[q] = { ...this.drafts[q], text: input.value() };
          this.editing = q;
        }
        cx.notify();
      }); // 打了字，「发送」按钮才从半透明变成能点
      input.on("focus", (_e, cx) => { this.typing = true; cx.notify(); });
      input.on("blur", (_e, cx) => { this.typing = false; cx.notify(); });
      return input;
    };
    this.inputs = { zh: makeInput("zh"), en: makeInput("en") };
    if (!checking()) cx.timer.every(30000, (cx) => { if (herdrWindow()?.visible) cx.notify(); }); // 只为刷新相对时间

    if (props()?.ensemble) { // 开的是指定的一场：先用上次的快照把画面拼出来，再去后台读
      this.dir = `${this.root}/${props().ensemble}`;
      if (this.loadSnapshot(props().ensemble)) this.loaded = true;
      this.loadSeen();
      try { this.voiceMap = JSON.parse(localStorage.getItem(`voices:${props().ensemble}`) ?? "{}") ?? {}; } catch { this.voiceMap = {}; }
      if (!checking()) { this.loadPending(cx); }
    }

    // 面板头的按钮发来的命令：only:<编号> 切换只看等我处理的事，latest:<编号> 回到最新一条。命令会送给所有显示中的副本，所以只处理编号对得上的。
    if (props()?.ensemble && !checking()) {
      cx.spawn(async (cx) => {
        for (;;) {
          const cmd = await nextCommand();
          const [name, id] = String(cmd).split(":");
          if (id !== props()?.ensemble) continue;
          if (name === "only" || name === "latest") { this.closeLookup(); this.refLimit = 0; }
          if (name === "only") { this.onlyNeeds = !this.onlyNeeds; this.toBottom = true; this.tab = "feed"; }
          else if (name === "latest") { this.toBottom = true; this.newCount = 0; this.tab = "feed"; this.pendingJump = null; }
          cx.notify();
        }
      });
    }

    cx.spawn(async (cx) => {
      await this.readEnvLang();
      await this.reload();
      if (this.dir && props()?.role !== "status" && !checking()) this.refreshScoreProvider(cx);
      this.publishView(cx); // 每次读完数据也写一次概况：看板 tab 不在前台时不会重画，入口上的件数只能靠这里更新
      cx.notify();
      if (checking()) return; // herdr-app check：渲染一次就够，不挂监听
      for (;;) {
        // 监听根目录：新开的合奏、成员和任务清单、看板的变化都在它下面
        let changed = [];
        try { changed = await watchFolder(this.root); } catch { await cx.sleep(10000); }
        await this.reload();
        if (this.dir && props()?.role !== "status" &&
            (this.scoreLookupDir !== this.dir || changed.includes(this.root) || changed.includes(`${this.root}/score-provider`))) {
          this.refreshScoreProvider(cx);
        }
        this.publishView(cx);
        cx.notify();
      }
    });
  }

  // 语言：选中的这场合奏的 ensemble.json 里的 lang（zh 或 en，旧文件没有就是 zh）；还没读到、或没有合奏时看 Herdr 环境里的设置
  get lang() {
    if (this.meta) return this.meta.lang === "en" ? "en" : "zh";
    return this.envLang;
  }

  get answerInput() {
    return this.inputs[this.lang];
  }

  // 没有合奏可看时的语言：ENSEMBLE_LANG（zh 或 en），再看 LC_ALL、LANG 里第一个非空的（以 zh 开头用中文），都没有就是英文
  async readEnvLang() {
    try {
      const r = await exec("sh", ["-c", 'printf "%s\\n%s\\n%s" "$ENSEMBLE_LANG" "$LC_ALL" "$LANG"']);
      const [forced, all, lang] = r.stdout.split("\n").map((x) => x.trim().toLowerCase());
      if (forced === "zh" || forced === "en") this.envLang = forced;
      else this.envLang = (all || lang || "").startsWith("zh") ? "zh" : "en";
    } catch { /* 默认英文 */ }
  }

  // 设定现在要画的文字
  useLang() {
    W = STR[this.lang];
    return W;
  }

  // 读数据 ------------------------------------------------------------------

  // 进行中的合奏，最新的在前。状态栏用指挥和在场成员的终端地址来找所在的 space。
  async listCandidates() {
    const want = props()?.ensemble;
    if (want) return [{ dir: `${this.root}/${want}`, meta: null, conductor: null }];
    const r = await exec("sh", ["-c", LIST_SH, "sh", this.root]);
    const found = [];
    for (const line of r.stdout.split("\n")) {
      const tab = line.indexOf("\t");
      if (tab < 0) continue;
      const meta = parseJson(line.slice(tab + 1), null);
      if (meta && !meta.ended) found.push({ dir: line.slice(0, tab), meta, conductor: null });
    }
    found.sort((x, y) => (y.meta.created ?? "").localeCompare(x.meta.created ?? ""));
    if (props()?.role === "status") { // 状态栏要知道每一场的指挥在哪个终端
      await Promise.all(found.map(async (c) => {
        const m = parseJson(await readTextFile(`${c.dir}/members.json`), { members: {} }).members;
        c.conductor = m?.conductor?.terminal ?? null;
        c.memberTerminals = Object.entries(m ?? {}).filter(([n, m]) => n !== "conductor" && !m.dismissed && m.terminal)
          .map(([, m]) => m.terminal);
      }));
    }
    return found;
  }

  // agents()、terminals() 每次调用都把整张表复制进 JS。画一帧时只取一次（this.frame 只在 render 期间存在），别的时候照常现取
  liveAgents() {
    return this.frame ? (this.frame.agents ??= agents()) : agents();
  }

  liveTerminals() {
    return this.frame ? (this.frame.terminals ??= terminals()) : terminals();
  }

  // 只随数据变的结果：帖子、任务、名册换了新对象（重读文件、用快照）才重算，悬停、展开这类重画直接复用。
  // 这三份数据从不原地修改，读到新内容时总是整个换掉，所以按对象是否相同判断就够了。
  derived() {
    const d = this.cache;
    if (d && d.posts === this.posts && d.tasks === this.tasks && d.members === this.members) return d;
    const taskMap = new Map();
    for (const k of this.tasks) if (!taskMap.has(k.id)) taskMap.set(k.id, k); // 和 find 一样，编号重复时取第一个
    const perTask = new Map();
    const first = {}; // 每个名字第一次出现（发帖或被点名）的序号
    for (const p of this.posts) {
      if (p.task) perTask.set(p.task, (perTask.get(p.task) ?? 0) + 1);
      for (const n of [p.agent, ...(p.mentions ?? [])]) if (!(n in first)) first[n] = p.seq;
    }
    const idNum = new Map(this.tasks.map((k) => [k.id, parseInt(k.id.slice(2), 10) || 0]));
    const byId = (x, y) => (idNum.get(x.id) ?? (parseInt(x.id.slice(2), 10) || 0)) - (idNum.get(y.id) ?? (parseInt(y.id.slice(2), 10) || 0));
    // 全部任务按编号排好（排序是稳定的，所以从里面筛出的一部分，和把那一部分单独排序的结果一样）
    const sorted = [...this.tasks].sort(byId);
    return this.cache = { posts: this.posts, tasks: this.tasks, members: this.members, taskMap, perTask, first, byId, sorted,
      others: Object.keys(this.members).filter((n) => n !== "conductor"), md: new Map() };
  }

  // 终端在哪个 space：先看 agents()，再看 panes() 和 spaces()。都是 Herdr 的实时数据。
  spaceOf(terminal) {
    const a = this.liveAgents().find((x) => x.address === terminal);
    if (a) return a.space;
    const p = panes().find((x) => x.terminal === terminal);
    return p ? spaces().find((s) => s.tabs.some((t) => t.id === p.tab))?.id ?? null : null;
  }

  // 现在该显示哪一场：props 指定的；状态栏是当前显示的 space 里的最新一场；否则最新一场。
  chooseDir() {
    const want = props()?.ensemble;
    if (want) return `${this.root}/${want}`;
    let list = this.cands ?? [];
    if (props()?.role === "status") {
      const here = spaces().find((s) => s.active)?.id;
      list = list.filter((c) => {
        if (!here) return false;
        const conductorSpace = c.conductor && this.spaceOf(c.conductor);
        return conductorSpace ? conductorSpace === here : c.memberTerminals?.some((terminal) => this.spaceOf(terminal) === here);
      });
      this.extra = Math.max(0, list.length - 1);
    }
    return list[0]?.dir ?? null;
  }

  resetFor(dir) {
    this.refLimit = 0;
    this.closeLookup();
    this.dir = dir;
    this.localMark = this.dismissedThrough = this.markFailed = null;
    this.pendingAnswers = {};
    this.drafts = {};
    this.pendingTrust = {};
    this.trustError = {};
    this.trustNoArmed = this.currentQ = this.editing = null;
    this.inputs?.zh?.set_value("");
    this.inputs?.en?.set_value("");
    this.loaded = false;
    this.meta = null;
    this.members = {};
    this.tasks = [];
    this.posts = [];
    this.context = null;
    this.history = null;
    this.selectedPost = null;
    this.error = null;
    this.missing = false;
    this.filter = null;
    this.open = new Set();
    this.toBottom = true;
  }

  // 快照：上次读到的画面，存在 localStorage 里，打开 tab 时先用它画出来，再在后台读文件。读写都可能失败，失败就当没有。
  loadSnapshot(id) {
    try {
      const snap = JSON.parse(localStorage.getItem(`snapshot:${id}`) ?? "null");
      if (!snap?.meta || !Array.isArray(snap.posts)) return false;
      this.meta = snap.meta;
      this.members = snap.members ?? {};
      this.tasks = snap.tasks ?? [];
      this.posts = snap.posts;
      this.context = snap.context ?? null;
      this.dataAt = snap.at ?? null;
      this.fromSnapshot = true;
      return true;
    } catch { return false; }
  }

  // 最多 10 秒存一次；写不进去（容量满）就只留 20 条再试一次，还不行就不存
  saveSnapshot() {
    if (!this.dir || !this.meta || Date.now() - this.lastSave < SNAPSHOT_EVERY) return;
    this.lastSave = Date.now();
    const id = this.dir.split("/").pop();
    for (const keep of [60, 20]) {
      try {
        const posts = this.posts.slice(-keep).map((p) => ({ ...p, text: String(p.text ?? "").slice(0, 4000) }));
        localStorage.setItem(`snapshot:${id}`, JSON.stringify({ at: this.dataAt, meta: this.meta, members: this.members, tasks: this.tasks, posts, context: this.context }));
        return;
      } catch { /* 下一轮再说 */ }
    }
  }

  async reload() {
    try {
      this.cands = await this.listCandidates();
      const dir = this.chooseDir();
      if (dir !== this.dir) this.resetFor(dir);
      if (!dir) { this.error = null; this.loaded = true; return; }
      const [meta, members, tasks, context] = await Promise.all([
        readTextFile(`${dir}/ensemble.json`), readTextFile(`${dir}/members.json`), readTextFile(`${dir}/tasks.json`),
        readTextFile(`${dir}/context.json`).catch(() => null)]);
      if (dir !== this.dir) return;
      if (meta == null) { // 目录没了：有快照或旧画面就继续画它，没有才算找不到
        this.missing = true;
        this.loaded = true;
        return;
      }
      this.missing = false;
      this.meta = parseJson(meta, this.meta);
      const roster = JSON.parse(members)?.members, list = JSON.parse(tasks)?.tasks;
      if (!roster || !Array.isArray(list)) throw new Error("members.json / tasks.json");
      await this.readBoard();
      if (dir !== this.dir) return;
      this.members = roster;
      this.tasks = list;
      // 对话长度：文件不存在是 null（成员卡上整块不画）；读到半截的坏文件时留着上一次的
      this.context = context == null ? null : parseJson(context, this.context);
      this.notifyConductorLoss();
      this.error = null;
      this.fromSnapshot = false;
      this.dataAt = Date.now();
      this.saveSnapshot();
    } catch (e) {
      this.error = String(e?.message ?? e); // 不清空已经显示的内容，标题栏会写明这是多久以前的
    }
    this.loaded = true;
  }

  // 第一次从头分段读，换文件或截短时也先在局部重建，成功后才替换旧画面。
  async readBoard() {
    const dir = this.dir;
    let history = this.history, limit = READ_BYTES, added = 0;
    for (;;) {
      const r = await exec("sh", ["-c", READ_SH, "sh", `${dir}/board.jsonl`, history?.id ?? "",
        String(history?.offset ?? 0), String(limit)]);
      if (dir !== this.dir) return;
      const header = /^(\d+:\d+) (\d+) (\d+)\n/.exec(r.stdout);
      if (r.code !== 0 || !header) throw new Error(r.stderr || "board.jsonl");
      const [, id, size, start] = header;
      if (history?.id !== id || history.offset !== Number(start)) {
        history = new BoardHistory(id);
        added = 0;
      }
      const text = r.stdout.slice(header[0].length);
      const complete = text.slice(0, text.lastIndexOf("\n") + 1);
      const batch = complete.split("\n").filter((line) => line.trim()).map((line) => JSON.parse(line));
      if (batch.some((p) => typeof p.seq !== "number")) throw new Error("board.jsonl");
      const bytes = utf8Len(complete);
      if (batch.length) {
        const last = history.pages.at(-1);
        if (last && history.offset + bytes - last.start <= READ_BYTES) {
          last.bytes = history.offset + bytes - last.start;
          last.end = batch.at(-1).seq;
        } else history.pages.push({ start: history.offset, bytes, end: batch.at(-1).seq });
      }
      history.append(batch);
      added += batch.length;
      // 不按末尾半行的长度倒推，截在汉字中间时解码后的字节数可能已变。
      history.offset += bytes;
      if (Number(size) - Number(start) <= limit) {
        history.partial = history.offset < Number(size);
        if (history !== this.history) {
          this.closeLookup();
          this.selectedPost = null;
          this.highlight = null;
          this.pendingJump = null;
        }
        this.history = history;
        this.posts = history.posts;
        break;
      }
      limit = complete ? READ_BYTES : limit * 2;
    }
    if (added) {
      if (this.lookup || this.refLimit) {
        // 保留原来第一行的位置，新增的帖子接在其后。
        this.feedLimit = Math.min(KEEP_POSTS, this.feedLimit + added);
      }
      if (!this.lookup && !this.refLimit && gapBelow(this.scroll) <= 1) this.toBottom = true;
      else this.newCount += added;
    }
  }

  historyNotice() {
    if (this.error || this.missing || this.history?.gap || this.history?.partial) return W.incomplete;
    return this.history ? null : W.loadingHistory;
  }

  // 成员状态和此刻在做什么：Herdr 自己的实时数据 --------------------------------

  // 按终端地址找 agents() 里的那一条；地址可能带机器前缀（vps/t7），所以也按「以 /终端 结尾」匹配
  agentOf(m) {
    if (!m.terminal) return null;
    const all = this.liveAgents();
    return all.find((x) => x.address === m.terminal) ?? all.find((x) => x.address?.endsWith(`/${m.terminal}`)) ?? null;
  }

  // 程序图标用的 program：agents() 有就用它，没有就用 terminals() 里同一个终端的
  programOf(m) {
    const a = this.agentOf(m);
    if (a?.program) return a.program;
    return this.liveTerminals().find((x) => x.address === m.terminal)?.program ?? null;
  }

  stateOf(m) {
    if (m.dismissed) return "gone";
    if (!m.terminal) return "none";
    const a = this.agentOf(m);
    if (a) return a.status ?? "none";
    const t = this.liveTerminals().find((x) => x.address === m.terminal);
    if (!t || (t.state && t.state !== "live")) return "gone";
    return t.status && typeof t.status === "string" ? t.status : "none";
  }

  noConductor() {
    const conductor = this.members.conductor;
    return Boolean(this.meta && !this.meta.ended && (!conductor?.terminal || this.stateOf(conductor) === "gone"));
  }

  notifyConductorLoss() {
    if (checking() || !this.noConductor()) return;
    const loss = this.posts.findLast((p) => p.kind === "conductor_lost" || p.kind === "conductor_back" || p.kind === "reopen");
    if (loss?.kind !== "conductor_lost" || loss.terminal !== this.members.conductor?.terminal) return;
    const id = `ensemble-conductor-lost:${this.dir}`;
    try {
      if (localStorage.getItem(id) === String(loss.seq)) return;
      const words = STR[this.lang];
      window.push_toast({ id, title: words.noConductor, description: this.meta.title, level: "warning" });
      localStorage.setItem(id, String(loss.seq));
    } catch { /* 看板自身也会显示状态 */ }
  }

  // 此刻在做什么：先用终端标题（去掉前面的符号）；标题为空、或只是终端地址、终端名、程序名时不算；
  // 退一步用「点了它名字的最新一条帖子」的第一行；都没有就是空
  activityOf(m, name) {
    // 先看点了它名字的最新一条帖子：Claude Code 的终端标题是整段会话的名字，不随手上的事变
    for (let i = this.posts.length - 1; i >= 0; i--) {
      const p = this.posts[i];
      if (p.kind === "rotate" && p.member === name) break; // 换过人：之前点它名的帖子是给旧成员的
      if (!(p.mentions ?? []).includes(name)) continue;
      return p.kind === "handoff_request" ? W.writingHandoff(p.seq) : W.workingOn(p.seq, this.firstLine(p));
    }
    const a = this.agentOf(m);
    const term = this.liveTerminals().find((x) => x.address === m.terminal);
    const title = (a?.title ?? term?.title ?? "").replace(/^[^\p{L}\p{N}~/]+/u, "").trim();
    const dull = [m.terminal, term?.name, a?.program?.name, a?.program?.key?.toLowerCase?.()].filter(Boolean).map((x) => String(x).toLowerCase());
    if (title && !dull.includes(title.toLowerCase()) && !/^ens-/i.test(title)) return title;
    return "";
  }

  unreadMentions(name) {
    const read = this.members[name]?.last_read_seq ?? 0;
    const seqs = this.history?.mentions.get(name) ?? [];
    let lo = 0, hi = seqs.length;
    while (lo < hi) {
      const mid = (lo + hi) >>> 1;
      if (seqs[mid] <= read) lo = mid + 1;
      else hi = mid;
    }
    return seqs.length - lo;
  }

  lastPostOf(name) {
    for (let i = this.posts.length - 1; i >= 0; i--) if (this.posts[i].agent === name) return this.posts[i];
    return null;
  }

  sortedMembers() {
    if (this.frame?.sorted) return this.frame.sorted; // 一帧里要用五六次，状态只取一次
    const list = Object.entries(this.members).filter(([, m]) => !m.dismissed).map(([name, m]) => {
      const st = this.stateOf(m);
      return { name, m, st: this.startupPrompt(m, st) ? "blocked" : st };
    });
    // 按入场先后排（指挥第一），状态变了不换位置，免得用户正要点的时候卡片跳走
    if (this.frame) this.frame.sorted = list;
    return list;
  }

  // 还算数的任务：指挥用 ens drop 作废的（状态 dropped）不上谱线、不进图例、不算进「共 n 项」，只在任务列表最后折成一行
  liveTasks() {
    return this.tasks.filter((k) => k.state !== "dropped");
  }

  taskById(id) {
    return this.derived().taskMap.get(id);
  }

  // 动作 --------------------------------------------------------------------

  peek(terminal) {
    if (terminal) run("terminal.peek", { terminal });
  }

  setFilter(kind, value) {
    this.refLimit = 0;
    this.closeLookup();
    const same = this.filter?.kind === kind && this.filter.value === value;
    this.filter = same ? null : { kind, value };
    this.feedLimit = FEED_PAGE;
    this.highlight = null;
    this.toBottom = true;
    this.newCount = 0;
    if (this.filter && this.tab !== "feed") this.tab = "feed"; // 窄窗口：筛选完去看帖子
  }

  showPost(p) {
    this.refLimit = 0;
    this.closeLookup();
    this.onlyNeeds = false;
    this.selectedPost = p;
    this.highlight = p.seq;
    this.goTo(p.seq);
  }

  visiblePosts() {
    let list = this.posts;
    const first = list[0]?.seq ?? Infinity;
    if (this.onlyNeeds) {
      const seqs = this.needSeqs();
      const older = this.questionState().open.map(({ p }) => p).filter((p) => p.seq < first);
      list = older.concat(list.filter((p) => seqs.has(p.seq)));
    } else if (this.selectedPost && this.selectedPost.seq === this.highlight && this.highlight < first) list = [this.selectedPost, ...list];
    if (!this.filter) return list;
    return list.filter(p => this.inScope(p, this.filter));
  }

  inScope(p, { kind, value }) {
    return kind === "member" ? p.agent === value || (p.mentions ?? []).includes(value) : p.task === value;
  }

  // 跳到某条帖子：被筛选挡住时先去掉筛选。真正滚动在下一次 render 里做（那时才知道它是第几个子元素）。
  goTo(seq) {
    if (this.filter && !this.visiblePosts().some((p) => p.seq === seq)) this.filter = null;
    const all = this.visiblePosts();
    const at = all.findIndex((p) => p.seq === seq);
    if (seq >= this.posts[0]?.seq && at >= 0 && all.length - at > this.feedLimit) this.feedLimit = all.length - at + 5; // 要跳的那条在没画出来的部分：多画一些
    this.highlight = seq;
    this.pendingJump = seq;
    this.toBottom = false;
    this.tab = "feed";
  }

  // 状态栏在当前空间打开这场合奏，和终端面板头用相同的标签名。
  openBoardTab(id, title) {
    this.useLang();
    const space = spaces().find((s) => s.active);
    if (!space) return;
    const suffix = ` [${id}]`;
    const boardTabs = new Set(panes().filter((p) => p.mod === "ensemble").map((p) => p.tab));
    const tabs = space.tabs.filter((tab) => boardTabs.has(tab.id));
    const legacy = W.tabName(title);
    const views = shared("ensemble.view") ?? {};
    const legacyOwners = Object.entries(views).filter(([, v]) => v &&
      (v.tabName === legacy || STR.zh.tabName(v.title) === legacy || STR.en.tabName(v.title) === legacy));
    const tab = tabs.find((x) => x.name.endsWith(suffix)) ??
      (legacyOwners.length === 1 && legacyOwners[0][0] === id ? tabs.find((x) => x.name === legacy) : null);
    if (tab) {
      run("tab.select", { id: tab.id });
      return;
    }
    run("tab.new", { space: space.id, name: legacy + suffix, mod: "ensemble", props: { ensemble: id, state_dir: this.root }, focus: true });
  }

  // 画：通用小部件 ---------------------------------------------------------------

  chip(t, text, color) {
    return div().flex().h(16).px(5).flex_none().rounded(4).items_center().text_size(10.5).bg(color + "26").text_color(color).child(text);
  }

  // 帖子标记的小标签颜色名 → theme() 里的颜色
  tone(t, name) {
    return { muted: t.muted, working: t.working, done: t.done, blocked: t.blocked, warn: t.ansi3, dim: t.dim, accent: t.accent }[name] ?? t.muted;
  }

  // 声部：指挥有自己的图标。其他成员第一次在场时，拿一个还没被在场成员用着的乐器（八种用完了才重复），之后在它在场期间不变，
  // 不因为别人入场离场而换；离场的成员保留它原来的乐器，但不再占着，新来的可以用。记在 voiceMap 里，也存进 localStorage（热重载后不变）。
  assignVoices() {
    const names = Object.keys(this.members).filter((n) => n !== "conductor");
    const used = () => new Set(names.filter((n) => !this.members[n].dismissed && this.voiceMap[n] !== undefined).map((n) => this.voiceMap[n]));
    let changed = false;
    for (const n of names) {
      if (this.members[n].dismissed || this.voiceMap[n] !== undefined) continue;
      const taken = used();
      let pick = VOICES.findIndex((_, i) => !taken.has(i));
      if (pick < 0) pick = names.indexOf(n) % VOICES.length;
      this.voiceMap[n] = pick;
      changed = true;
    }
    if (changed && this.dir) {
      try { localStorage.setItem(`voices:${this.dir.split("/").pop()}`, JSON.stringify(this.voiceMap)); } catch { /* 丢了就重新分 */ }
    }
  }

  voiceOf(name) {
    if (name === "conductor") return "voice-conductor.svg";
    const i = this.voiceMap[name];
    if (i !== undefined) return VOICES[i];
    const at = this.derived().others.indexOf(name);
    return at < 0 ? null : VOICES[at % VOICES.length];
  }

  avatar(t, name, size, color) {
    const file = this.voiceOf(name);
    return file ? svg(`${ASSETS}${file}`).size(size).flex_none().text_color(color ?? t.muted) : null;
  }

  // 问题和回答：问题是 kind 为 question 的帖子，回答是 kind 为 answer、q 相同的帖子，以最后一条为准。
  // open：没人回答；answered：回答了、发问人还没接着发帖（这时在提示区里收成一行）；发问人发过帖之后就不再出现。
  questionState() {
    if (this.meta?.ended) return { open: [], answered: [] };
    if (this.frame?.questions) return this.frame.questions; // 一帧里要用两三次；第一次已经清掉了写进看板的「正在送出」，再算结果相同
    const open = [], answered = [];
    for (const { p, last } of this.history?.questions.values() ?? []) {
      const pend = this.pendingAnswers[p.q];
      const draft = this.drafts[p.q];
      if (last && pend?.text === last.text) { delete this.pendingAnswers[p.q]; this.savePending(); }
      if (last && draft && draft.submitted === last.text && draft.text === last.text) {
        delete this.drafts[p.q];
        if (this.editing === p.q) this.editing = null;
        if (this.currentQ === p.q) this.answerInput.set_value("");
      }
      if (this.pendingAnswers[p.q]) { answered.push({ p, last: { text: pend.text, via: null, time: null, pending: true } }); continue; }
      if (!last) open.push({ p, last: null });
      else if (this.drafts[p.q] || this.editing === p.q || this.history.lastBy.get(p.agent) <= last.seq) answered.push({ p, last });
    }
    if (this.frame) this.frame.questions = { open, answered };
    return { open, answered };
  }

  // Choose the executable before starting it. A timeout can follow a successful write.
  runEns(dir, args, timeout) {
    const script = 'export ENSEMBLE_STATE_DIR="$1"; cmd="$2"; shift 2; if [ ! -x "$cmd" ]; then cmd=ens; fi; exec "$cmd" "$@"';
    return exec("sh", ["-c", script, "sh", this.root, `${dir}/bin/ens`, ...args], { timeout });
  }

  async runCard(dir, args, timeout) {
    const words = STR[this.lang];
    try {
      const r = await this.runEns(dir, args, timeout);
      if (r.code === 0) return null;
      return (r.stderr || r.stdout || words.exitCode(r.code)).trim().split("\n")[0];
    } catch { return words.uncertain; }
  }

  sendAnswer(q, text, cx, previous = this.displayedAnswer, dir = this.dir) {
    text = (text ?? "").trim();
    if (checking() || dir !== this.dir || this.fromSnapshot || this.missing || this.error ||
        !q || q !== this.currentQ || !text || this.pendingAnswers[q] || !this.history?.questions.has(q)) return;
    if (this.history.questions.get(q).last?.text === text) {
      delete this.drafts[q];
      this.editing = null;
      this.answerInput.set_value("");
      cx.notify();
      return;
    }
    const pending = this.pendingAnswers[q] = { text, at: Date.now(), previous };
    this.savePending();
    delete this.drafts[q];
    this.editing = this.currentQ = null;
    this.answerInput.set_value("");
    cx.notify();
    const args = ["answer", "--user", "-e", dir.split("/").pop(), "--previous", String(previous), "--", q, text];
    cx.spawn(async (cx) => {
      const message = await this.runCard(dir, args, 15000);
      if (this.pendingAnswers[q] !== pending) return;
      await this.checkAnswer(q, pending, message);
      cx.notify();
    });
  }

  async checkAnswer(q, pending, message) {
    if (this.pendingAnswers[q] !== pending) return;
    await this.reload();
    if (this.pendingAnswers[q] !== pending) return;
    delete this.pendingAnswers[q];
    this.savePending();
    if (this.history?.questions.get(q)?.last?.text === pending.text) return;
    this.drafts[q] = { ...pending, submitted: pending.text, message: message || STR[this.lang].uncertain };
    if (!this.editing || this.editing === q) this.editAnswer(q);
  }

  editAnswer(q, last) {
    this.editing = this.currentQ = q;
    this.displayedAnswer = last?.seq ?? 0;
    this.answerInput.set_value(this.drafts[q]?.text ?? last?.text ?? "");
  }

  async runShareCommand(command, args, timeout) {
    return exec("/usr/bin/env", [`ENSEMBLE_STATE_DIR=${this.root}`, command, ...args], { timeout });
  }

  refreshScoreProvider(cx) {
    const dir = this.scoreLookupDir = this.dir;
    this.scoreProvider = null;
    const lookup = this.scoreLookup = (async () => {
      for (const command of [`${dir}/bin/ens`, "ens"]) {
        try {
          const r = await this.runShareCommand(command, ["share", "--score-available"], 15000);
          if (r.code === 0) {
            const info = JSON.parse(r.stdout);
            if (typeof info.available === "boolean") return { ...info, command };
          }
        } catch { /* try the installed command */ }
      }
      return { available: false };
    })();
    cx.spawn(async (cx) => {
      const info = await lookup;
      if (this.scoreLookup !== lookup) return;
      this.scoreProvider = info;
      cx.notify();
    });
  }

  scoreTip(w, info = this.scoreProvider) {
    const quote = typeof info?.cost === "number" && typeof info.currency === "string" && typeof info.seconds === "number";
    return quote ? `${w.scoreTip} ${w.scoreEstimate(info.cost, info.currency, info.seconds)}` : w.scoreTip;
  }

  shareTooltip(w) {
    if (this.sharing) return this.sharing;
    const action = this.scoreProvider == null && !checking() ? w.scoreChecking : this.scoreProvider?.available
      ? `${w.shareScoreTip} ${this.scoreTip(w)}` : w.sharePlainTip;
    return [this.shareError || this.shareNotice, action, w.sharePickerTip].filter(Boolean).join("\n");
  }

  toggleSharePicker(cx) {
    this.pickerOpen = false;
    this.sharePicker = !this.sharePicker;
    cx.notify();
  }

  sharePickerView(t) {
    return h_flex().id("share-picker").gap(4).flex_wrap().items_center()
      .children(["chamber", "lofi", "plain"].map((style, i) =>
        div().id(`share-${style}`).rounded(5).px(6).py(4).text_size(12).text_color(t.foreground)
          .cursor_pointer().hover((s) => s.bg(t.hover)).tooltip(style === "plain" ? W.plainTip : this.scoreTip(W))
          .on_click((e, cx) => this.shareStaff(cx, style)).child(W.scoreOptions[i])));
  }

  shareStaff(cx, choice) {
    if (this.sharing || !this.dir) return;
    this.sharePicker = false;
    this.pickerOpen = false;
    const w = STR[this.lang];
    const dir = this.dir;
    if (choice !== "plain" && this.scoreLookupDir !== dir) this.refreshScoreProvider(cx);
    const lookup = this.scoreLookup;
    this.sharing = choice === "plain" ? w.sharing : w.scoreChecking;
    this.shareNotice = null;
    this.shareError = null;
    cx.notify();
    cx.spawn(async (cx) => {
      try {
        const info = choice === "plain" ? this.scoreProvider : await lookup;
        const style = choice ?? (info?.available ? "chamber" : "plain");
        const scored = style !== "plain";
        this.sharing = scored ? `${w.scoring} ${this.scoreTip(w, info)}` : choice ? w.sharing : w.shareWaiting;
        cx.notify();
        const id = dir.split("/").pop();
        const plain = ["share", "-e", id, "-o", `~/Downloads/${id}-${Date.now()}.mp4`, "--reveal"];
        const args = [...plain];
        if (choice !== "plain") args.push("--ask");
        if (scored) args.push("--score", style, "--yes");
        const timeout = scored ? 600000 : 390000;
        let command = info?.command ?? `${dir}/bin/ens`;
        let r;
        try {
          r = await this.runShareCommand(command, args, timeout);
          if (command !== "ens" && [2, 126, 127].includes(r.code)) {
            command = "ens";
            r = await this.runShareCommand(command, args, timeout);
          }
        } catch (err) {
          if (!scored || !/timed out|timeout/i.test(String(err))) throw err;
          r = { code: 124 };
        }
        const timedOut = scored && r.code === 124;
        if (timedOut) {
          this.sharing = w.sharing;
          cx.notify();
          r = await this.runShareCommand(command, plain, 390000);
        }
        if (r.code !== 0 || !r.stdout.trim()) throw new Error(r.stderr || w.shareError);
        this.shareNotice = [timedOut ? w.scoreExportTimeout : "", (r.stderr || "").trim().split("\n").pop()].filter(Boolean).join("\n");
      } catch (err) {
        this.shareError = String(err.message || err).split("\n")[0];
      }
      this.sharing = false;
      cx.notify();
    });
  }

  // instrument 给了名字时：用它演奏，并存成以后的默认音色（ens play --save 写进状态目录的 instrument 文件）
  playStaff(cx, instrument) {
    if (this.playing || !this.dir) return;
    this.playing = true;
    this.pickerOpen = false;
    if (instrument) this.instrument = instrument;
    cx.notify();
    const args = ["play", "-e", this.dir.split("/").pop(), ...(instrument ? ["--instrument", instrument, "--save"] : [])];
    cx.spawn(async (cx) => {
      try {
        // 先用这场合奏自己的 ens；它太旧、没有 play 命令时，再试 PATH 上的 ens
        let r = null;
        try { r = await exec(`${this.dir}/bin/ens`, args, { timeout: 300000 }); } catch { /* 下面再试 */ }
        if (!r || r.code !== 0) await exec("ens", args, { timeout: 300000 });
      } catch { /* 奏不出来就算了 */ }
      this.playing = false;
      cx.notify();
    });
  }

  // 打开选乐器的一行，并读出现在的默认音色（状态目录下的 instrument 文件；没有就是竖琴）
  openPicker(cx) {
    this.sharePicker = false;
    this.pickerOpen = true;
    cx.notify();
    cx.spawn(async (cx) => {
      let name = "";
      try { name = ((await exec("sh", ["-c", 'cat "$1/instrument" 2>/dev/null', "sh", this.root])).stdout || "").trim().toLowerCase(); } catch { /* 用竖琴 */ }
      this.instrument = INSTRUMENTS.includes(name) ? name : INSTRUMENTS[0];
      cx.notify();
    });
  }

  // 选乐器的一行：八个图标，和成员卡上的乐器是同一套；现在用的那个亮着。点一个就用它演奏并记住
  pickerView(t) {
    const now = this.instrument ?? INSTRUMENTS[0];
    return h_flex().id("staff-picker").gap(2).px(2).items_center()
      .child(div().text_size(11).text_color(t.dim).mr(4).child(W.pickTitle))
      .children(INSTRUMENTS.map((name) => div().id(`pick-${name}`).flex().items_center().justify_center().w(24).h(24).rounded(5).cursor_pointer()
        .bg(name === now ? t.hover : "#00000000").hover((s) => s.bg(t.hover)).tooltip(W.instrument[name])
        .on_click((e, cx) => this.playStaff(cx, name))
        .child(svg(`${ASSETS}voice-${name}.svg`).size(18).text_color(name === now ? t.foreground : t.dim))));
  }

  // 「正在送出」的记录也存进 localStorage：mod 热重载（换了新版文件）会丢掉实例里的状态，不存的话回答还在路上，卡片又出现了
  savePending() {
    try { localStorage.setItem(`pending:${this.dir.split("/").pop()}`, JSON.stringify(this.pendingAnswers)); } catch { /* 丢了就丢了 */ }
  }

  loadPending(cx) {
    try {
      const all = JSON.parse(localStorage.getItem(`pending:${this.dir.split("/").pop()}`) ?? "{}");
      for (const [q, v] of Object.entries(all)) {
        const left = 15000 - (Date.now() - (v?.at ?? 0));
        if (typeof v?.text !== "string" || left <= -45000) continue; // 太旧的不管
        this.pendingAnswers[q] = v;
        cx.timer.after(Math.max(0, left), (cx) => cx.spawn(async (cx) => {
          await this.checkAnswer(q, v, null);
          cx.notify();
        }));
      }
    } catch { /* 当没有 */ }
  }

  // 问题卡片：问题、选项按钮、输入框和发送按钮
  questionCard(t, { p, last }) {
    const dir = this.dir, previous = this.displayedAnswer = last?.seq ?? 0;
    const age_ = ago(p.time);
    const body = TextView.markdown(`q-${p.q}-body`, this.markdownOf(p.text)).raw_html(false).selectable(true).scrollable(false);
    const options = (p.options ?? []).map((o, i) => div().flex().id(`qo-${p.q}-${i}`).h(26).px(10).rounded(6).items_center().text_size(12)
      .bg(t.raised).border(1).border_color(t.border).text_color(t.foreground)
      .cursor_pointer().hover((s) => s.bg(t.hover)).on_click((e, cx) => this.sendAnswer(p.q, o, cx, previous, dir)).child(o));
    const empty = !(this.answerInput.value() ?? "").trim();
    const send = div().flex().id(`qs-${p.q}`).h(32).px(12).rounded(8).flex_none().items_center().text_size(12).font_medium()
      .bg(t.solid).text_color(t.solid_foreground)
      .when(empty, (el) => el.opacity(0.5))
      .when(!empty, (el) => el.cursor_pointer().on_click((e, cx) => this.sendAnswer(p.q, this.answerInput.value(), cx, previous, dir)))
      .child(W.send);
    const box = div().id("answer-box").flex_1().min_w(0).h(32).px(10).flex().items_center().rounded(8).border(1)
      .border_color(this.typing ? t.accent : t.border).bg(t.background).cursor_text()
      .on_mouse_down("left", (_e, cx) => cx.stop_propagation())
      .child(Input.new(this.answerInput).h_full().text_size(12).text_color(t.foreground));
    return v_flex().gap(6).px(10).py(8).max_w(880)
      .child(div().text_size(11.5).text_color(t.muted).child(W.asked(p.agent, p.q, age_)))
      .child(div().text_size(12.5).text_color(t.foreground).child(body))
      .child(last ? div().text_size(12).text_color(t.muted).child(W.currentAnswer(last.text)) : div())
      .child(options.length ? h_flex().gap(6).flex_wrap().children(options) : div())
      .child(h_flex().gap(8).items_center().child(box).child(send))
      .child(this.drafts[p.q]?.message ? div().text_size(11.5).text_color(t.blocked).child(this.drafts[p.q].message) : div());
  }

  sectionTitle(t, text, right) {
    return h_flex().h(26).items_center().gap(8).px(2)
      .child(div().text_size(11.5).font_medium().text_color(t.dim).child(text))
      .child(div().flex_1()).child(right ?? div());
  }

  // 可以展开收起的一行：名字加 chevron
  foldRow(t, id, text, open, toggle) {
    return h_flex().id(id).h(26).px(2).gap(4).items_center().cursor_pointer().text_size(11.5).text_color(t.dim)
      .hover((s) => s.bg(t.hover)).rounded(5)
      .on_click((e, cx) => { toggle(); cx.notify(); })
      .child(svg(`mods/workspace-chrome/chevron-${open ? "down" : "right"}.svg`).size(12).text_color(t.dim))
      .child(text);
  }

  // 提示区「等着处理的事」 -----------------------------------------------------------

  startupPrompt(m, st) {
    const sp = m.startup_prompt;
    return m.terminal && sp?.terminal === m.terminal && !m.dismissed &&
      !["working", "done", "gone"].includes(st) ? sp : null;
  }

  trustKey(m, st) {
    const sp = this.startupPrompt(m, st);
    if (this.fromSnapshot || this.missing || this.error || sp?.kind !== "trust" ||
        !sp.cwd?.startsWith("/") || !m.workspace?.startsWith("/") || !(sp.at > 0) ||
        !["claude", "codex", "agy", "pi", "grok"].includes(m.agent)) return null;
    return JSON.stringify([m.terminal, m.agent, m.workspace, sp.cwd, sp.at]);
  }

  trustItems() {
    if (this.meta?.ended) return [];
    const out = [];
    for (const { name, m, st } of this.sortedMembers()) {
      const key = this.trustKey(m, st);
      if (key) out.push({ name, m, sp: m.startup_prompt, key });
    }
    return out;
  }

  sendTrust(name, no, cx, dir, key) {
    const m = this.members[name];
    if (checking() || !m || this.dir !== dir || this.meta?.ended || !key ||
        this.trustKey(m, this.stateOf(m)) !== key || m.trust_attempt === m.terminal ||
        this.pendingTrust[key] || this.trustError[key]) return;
    const pending = this.pendingTrust[key] = {};
    this.trustNoArmed = null;
    cx.notify();
    const args = ["trust", name, "--user", "-e", dir.split("/").pop(), "--card", key, ...(no ? ["--no"] : [])];
    cx.spawn(async (cx) => {
      const message = await this.runCard(dir, args, 20000);
      if (this.pendingTrust[key] !== pending) return;
      await this.reload();
      if (this.pendingTrust[key] !== pending) return;
      delete this.pendingTrust[key];
      const current = this.members[name];
      if (current && this.trustKey(current, this.stateOf(current)) === key) this.trustError[key] = message || STR[this.lang].uncertain;
      cx.notify();
    });
  }

  // 目录说明：这场合奏的工作目录 / ens 为它建的独立工作区 / 其他
  trustWhere(m, cwd) {
    if (this.meta?.cwd && cwd === this.meta.cwd) return { text: W.trustWsCwd, other: false };
    if (m.workspace && m.workspace !== this.meta?.cwd && !cwd.split("/").includes("..") &&
        (m.workspace === cwd || cwd.startsWith(m.workspace.replace(/\/$/, "") + "/"))) return { text: W.trustWsTree, other: false };
    return { text: W.trustOther, other: true };
  }

  trustCard(t, { name, m, sp, key }) {
    const dir = this.dir;
    const pending = this.pendingTrust[key];
    const row = (id, child) => v_flex().id(id).flex_none().px(10).py(8).gap(6).child(child);
    const cwd = sp.cwd;
    const where = this.trustWhere(m, cwd);
    const voice = this.voiceOf(name);
    const armed = this.trustNoArmed === key;
    const decline = ["claude", "agy", "grok"].includes(m.agent);
    const err = this.trustError[key] || (m.trust_attempt === m.terminal && W.uncertain);
    const btn = (id, label, solid, onClick) => div().flex().id(id).h(26).px(10).flex_none().rounded(6).items_center().text_size(12)
      .cursor_pointer().when(solid, (el) => el.bg(t.solid).text_color(t.solid_foreground).font_medium())
      .when(!solid, (el) => el.bg(t.raised).border(1).border_color(t.border).text_color(t.foreground).hover((s) => s.bg(t.hover)))
      .on_mouse_down("left", (_e, cx) => cx.stop_propagation())
      .on_click((e, cx) => { onClick(cx); cx.notify(); }).child(label);
    return row(`trust-${name}`, v_flex().gap(6)
      .child(h_flex().gap(6).items_center()
        .child(voice ? svg(`${ASSETS}${voice}`).size(16).flex_none().text_color(t.blocked) : div())
        .child(div().flex_1().min_w(0).truncate().text_size(12).font_medium().child(W.trustTitle(name)))
        .child(sp.at ? div().text_size(11).text_color(t.dim).flex_none().child(ago(new Date(sp.at * 1000))) : div()))
      .child(h_flex().gap(8).items_center().pl(22)
        .child(div().min_w(0).flex_shrink().overflow_hidden().whitespace_nowrap().text_ellipsis_middle().text_size(11.5).font_family("Menlo").text_color(where.other ? t.ansi3 : t.muted).child(cwd))
        .child(div().flex_none().text_size(11).text_color(where.other ? t.ansi3 : t.dim).child(where.text)))
      .when(Boolean(err || pending), (el) => el.child(div().pl(22).text_size(11.5).text_color(t.blocked).child(pending ? W.trustSending(name) : err)))
      .child(h_flex().gap(8).items_center().flex_wrap().pl(22)
        .when(!pending && !err, (el) => el.child(btn(`trust-y-${name}`, W.trustYes, true, (cx) => this.sendTrust(name, false, cx, dir, key))))
        .when(!pending && !err && decline, (el) => el.child(btn(`trust-n-${name}`, armed ? W.trustNoAgain(name) : W.trustNo, false, (cx) => {
          if (this.trustNoArmed === key) { this.sendTrust(name, true, cx, dir, key); return; }
          this.trustNoArmed = key;
          cx.timer.after(4000, (cx) => { if (this.trustNoArmed === key) { this.trustNoArmed = null; cx.notify(); } });
        })))
        .child(div().id(`trust-t-${name}`).text_size(11).text_color(t.dim).cursor_pointer().hover((s) => s.text_color(t.foreground))
          .on_mouse_down("left", (_e, cx) => cx.stop_propagation())
          .on_click((e, cx) => { if (this.dir === dir && this.members[name]?.terminal === m.terminal) this.peek(m.terminal); cx.notify(); }).child(err || pending ? W.openTerminal : decline ? W.trustTerm : W.trustRefuseTerm))));
  }

  youItems() {
    if (this.meta?.ended) return [];
    const items = [], dir = this.dir;
    for (const { name, m, st } of this.sortedMembers()) {
      const sp = this.startupPrompt(m, st);
      if ((!sp && st !== "blocked") || this.trustKey(m, st)) continue;
      const since = sp?.at ? sp.at * 1000 : this.agentOf(m)?.since;
      items.push({ id: `ab-${name}`, text: `${name} · ${W.dialogs[sp?.kind] ?? W.dialogs.unknown}`,
        at: since ? new Date(since) : null, button: W.openTerminal,
        act: () => { if (dir === this.dir && this.members[name]?.terminal === m.terminal) this.peek(m.terminal); } });
    }
    return items;
  }

  // 指挥手上的事：不要求用户动手，但用户想知道看过没有。每件的 key 带上它依据的帖子序号，所以同一个任务再交一次报告就是新的一件。
  handItems() {
    if (this.meta?.ended) return [];
    const items = [];
    for (const k of this.tasks) {
      if (k.state !== "reported") continue;
      const report = this.history?.reports.get(k.id);
      const post = report?.seq === k.result_seq ? report : null;
      items.push({ key: `task:${k.id}:${k.result_seq ?? 0}`, text: W.doneLine(k.owner ?? W.aMember, k.id),
        at: parseTime(post?.time), act: () => post ? this.showPost(post) : this.setFilter("task", k.id) });
    }
    const alive = (n) => this.members[n] && !this.members[n].dismissed;
    for (const p of this.history?.blocked.values() ?? []) {
      if (alive(p.agent)) items.push({ key: `blocked:${p.seq}`, text: W.decideLine(p.agent, this.firstLine(p)), at: parseTime(p.time), act: () => this.showPost(p) });
    }
    for (const [name, p] of this.history?.context ?? []) {
      const c = contextNote(p);
      if (alive(name)) items.push({ key: `context:${p.seq}`, text: W.ctxHand(name, W.num(c.tokens), c.second), at: parseTime(p.time), act: () => this.showPost(p) });
    }
    const scribe = this.history?.stall;
    if (scribe) items.push({ key: `stall:${scribe.seq}`, text: W.stallLine(this.firstLine(scribe)), at: parseTime(scribe.time), act: () => this.showPost(scribe) });
    for (const { p, last } of this.questionState().answered) {
      if (this.editing === p.q) continue; // 点了「改答案」：它回到上面的提示区
      const first = stripLead(last.text).split("\n")[0].slice(0, 80);
      const text = last.via ? W.answeredChat(p.q, first, last.via, p.agent) : W.answeredLine(p.q, first, p.agent);
      const edit = () => this.editAnswer(p.q, last);
      items.push({ key: last.pending ? `answer:${p.q}:pending` : `answer:${p.q}:${last.seq}`, text,
        at: last.pending ? new Date(this.pendingAnswers[p.q]?.at ?? Date.now()) : parseTime(last.time),
        pending: Boolean(last.pending), forceSeen: Boolean(last.pending), edit,
        act: () => { if (!last.pending) this.showPost(last); } });
    }
    const conductorWorking = this.members.conductor ? this.stateOf(this.members.conductor) === "working" : false;
    for (const it of items) {
      it.seen = Boolean(it.forceSeen) || this.seen.has(it.key);
      it.stale = Boolean(it.at) && Date.now() - it.at.getTime() > STALE_MS && !conductorWorking;
    }
    items.sort((x, y) => (x.at?.getTime() ?? 0) - (y.at?.getTime() ?? 0));
    return items;
  }

  // 看过的记号：每个用户本地的，存在 localStorage 的 seen:<编号> 里，不写进合奏的状态文件
  loadSeen() {
    try {
      const arr = JSON.parse(localStorage.getItem(`seen:${this.dir.split("/").pop()}`) ?? "[]");
      this.seen = new Set(Array.isArray(arr) ? arr : []);
    } catch { this.seen = new Set(); }
  }

  markSeen(keys) {
    for (const k of keys) this.seen.add(k);
    try { // 顺手清掉已经消失的件
      const current = new Set(this.handItems().map((x) => x.key));
      localStorage.setItem(`seen:${this.dir.split("/").pop()}`, JSON.stringify([...this.seen].filter((k) => current.has(k) || keys.includes(k))));
    } catch { /* 存不进去就只在这次打开里有效 */ }
  }

  // 「等你处理」的件数：终端在等批准的成员加没回答的问题（和提示区里标「等你」的是同一批）
  needsCount() {
    if (this.meta?.ended) return 0;
    return this.youItems().length + this.trustItems().length + this.questionState().open.length;
  }

  // 「只看等我处理的事」要显示的帖子：没回答的问题，和在等批准的成员最后发的那条
  needSeqs() {
    const set = new Set(this.questionState().open.map((x) => x.p.seq));
    for (const { name, st } of this.sortedMembers()) {
      if (st !== "blocked") continue;
      const seq = this.history?.lastBy.get(name) ?? this.lastPostOf(name)?.seq;
      if (seq) set.add(seq);
    }
    return set;
  }

  // 把概况写进 shared("ensemble.view")，面板头的按钮读它。只有开着具体一场的看板 tab 才写；内容没变就不写（setShared 会让所有 mod 重绘）。
  publishView(cx) {
    const id = props()?.ensemble;
    if (!id || !this.meta || !this.history || checking()) return;
    this.useLang();
    const view = { title: this.meta.title, needs: this.needsCount(), only: this.onlyNeeds, conductor: this.members.conductor?.terminal ?? null, lang: this.lang, tabName: W.tabName(this.meta.title) };
    const key = JSON.stringify(view);
    if (key === this.lastView) return;
    this.lastView = key;
    cx.spawn(async () => {
      const all = shared("ensemble.view") ?? {};
      if (JSON.stringify(all[id]) !== key) setShared("ensemble.view", { ...all, [id]: view });
    });
  }

  firstLine(p) {
    return (this.summaryOf(p) ?? stripLead(p.text).split("\n")[0]).slice(0, 90);
  }

  allButton(t) {
    return div().id("all-ensembles").flex_none().px(6).py(3).rounded(5).text_size(11.5).text_color(t.muted)
      .cursor_pointer().hover(s => s.bg(t.hover)).tooltip(W.allTip).child(W.allTitle)
      .on_click((_e, cx) => {
        this.overview = {};
        this.refreshOverview(cx, this.overview);
        cx.notify();
      });
  }

  refreshOverview(cx, view) {
    if (view !== this.overview || checking()) return;
    cx.spawn(async cx => {
      try {
        const r = await this.runEns(this.dir, ["survey", "--pending"], 20000);
        if (r.code !== 0) throw Error();
        const report = JSON.parse(r.stdout);
        if (!Array.isArray(report.ensembles)) throw Error();
        view.report = report;
        view.at = Date.now();
        view.failed = false;
      } catch { view.failed = true; }
      if (view !== this.overview) return;
      cx.notify();
      cx.timer.after(30000, cx => this.refreshOverview(cx, view));
    });
  }

  overviewView(t, root, narrow) {
    const view = this.overview, report = view.report;
    const groups = report?.ensembles ?? [];
    const count = groups.reduce((n, g) => n + g.items.length, 0);
    const button = (id, label, action) => div().id(id).flex_none().px(8).py(4).rounded(5).bg(t.chrome)
      .text_size(11.5).cursor_pointer().hover(s => s.bg(t.hover)).tooltip(label).child(label)
      .on_click((_e, cx) => { if (this.overview === view && view.report === report) action(cx); });
    const close = cx => { this.overview = null; cx.notify(); };
    root.child(h_flex().h(44).flex_none().px(12).gap(8).border_b(1).border_color(t.border)
      .child(div().font_semibold().text_size(14).child(W.allTitle))
      .child(div().flex_1().text_color(t.dim).child(report ? String(count) : ""))
      .child(button("overview-back", W.allBack, close)));
    const list = v_flex().id("all-list").flex_1().min_h(0).overflow_y_scrollbar().mode("always")
      .items_center().p(10).gap(10).bg(t.background);
    if (view.failed) list.child(div().text_color(t.ansi3).child(W.allFailed));
    else if (!report) list.child(W.allLoading);
    else if (report.terminal_checks === "unavailable") list.child(div().text_color(t.ansi3).child(W.allPartial));
    else if (!groups.length) list.child(W.allEmpty);
    const clip = text => div().flex_1().min_w(0).truncate().tooltip(text).child(text);
    for (const g of groups) {
      const card = v_flex().w_full().max_w(FEED_MAX).flex_none().p(10).gap(6).rounded(8)
        .bg(t.surface).border(1).border_color(t.border);
      const title = div().font_semibold().truncate().tooltip(g.title || g.id).child(g.title || g.id);
      const id = div().flex_none().text_size(11).text_color(t.muted).child(g.id);
      if (!g.title) card.child(title);
      else if (narrow) card.child(title).child(id);
      else card.child(h_flex().gap(8).child(title.min_w(0)).child(id));
      if (g.cwd) card.child(div().truncate().text_size(11).text_color(t.muted).tooltip(g.cwd).child(g.cwd));
      if (g.unreadable) card.child(div().text_color(t.ansi3).child(W.allUnreadable));
      for (const [i, item] of g.items.entries()) {
        const { kind, member, terminal } = item;
        const board = ["ask", "share", "orphan"].includes(kind);
        const category = kind === "ask" ? item.q + " · " + item.text.split("\n")[0]
          : kind === "share" ? W.allShare : kind === "orphan" ? W.noConductor : W.dialogs[kind] ?? W.dialogs.unknown;
        const age = item.age_seconds == null ? W.allUnknown : ago(new Date(view.at - item.age_seconds * 1000));
        const owner = member === "conductor" ? W.conductorTag : member;
        const jump = button("jump-" + g.id + "-" + i, board ? W.allBoard : W.openTerminal, cx => {
          if (board) {
            close(cx);
            if (this.dir !== this.root + "/" + g.id) this.openBoardTab(g.id, g.title || g.id);
          } else this.peek(terminal);
        });
        const row = v_flex().gap(4).pt(6).border_t(1).border_color(t.border);
        row.child(h_flex().gap(6).child(clip(category)).child(div().flex_none().text_size(11).text_color(t.dim).child(age)));
        const who = h_flex().gap(6).text_size(11.5).text_color(t.muted).child(clip(owner));
        if (terminal) who.child(div().flex_none().child(terminal));
        if (narrow) row.child(who).child(h_flex().child(jump));
        else row.child(who.child(jump));
        card.child(row);
      }
      list.child(card);
    }
    return root.child(list);
  }

  attentionView(t, narrow) {
    const items = this.youItems();
    const { open, answered } = this.questionState();
    // 点了「改答案」的已回答的问题，也在这里展开成卡片
    const editingAnswered = this.editing ? answered.find((x) => x.p.q === this.editing && !x.last.pending) : null;
    const trusts = this.trustItems();
    if (!items.length && !open.length && !editingAnswered && !trusts.length) return null;
    const shown = this.showAllAttention ? items : items.slice(0, 4);
    const actBtn = (id, label, onClick) => div().flex().id(id).h(22).px(8).flex_none().rounded(5).items_center().text_size(11.5).cursor_pointer()
      .bg(t.solid).text_color(t.solid_foreground)
      .on_mouse_down("left", (_e, cx) => cx.stop_propagation())
      .on_click((e, cx) => { onClick(); cx.notify(); }).child(label);
    const line = (id, text, at, btn, onRow) => h_flex().id(id).h(30).px(10).gap(8).items_center().cursor_pointer().hover((s) => s.bg(t.hover)).rounded(6)
      .on_click((e, cx) => { onRow(); cx.notify(); })
      .child(div().flex_1().min_w(0).truncate().text_size(12).child(text))
      .child(at ? div().text_size(11).text_color(t.dim).flex_none().child(ago(at)) : div())
      .child(btn);

    // 问题：最早没回答的（或用户点了「回答」「改答案」的那个）展开成卡片，其余各收成一行
    const cards = editingAnswered ? [...open, editingAnswered] : open;
    const wanted = this.editing && cards.find((x) => x.p.q === this.editing);
    const expanded = wanted ?? open[0] ?? null;
    this.currentQ = expanded?.p.q ?? null;
    const qRows = [];
    for (const item of cards) {
      const { p } = item;
      if (item === expanded) { qRows.push(this.questionCard(t, item)); continue; }
      const first = stripLead(p.text).split("\n")[0].slice(0, 80);
      const go = () => this.editAnswer(p.q);
      qRows.push(line(`q-${p.q}`, W.askedLine(p.agent, p.q, first), null, actBtn(`q-${p.q}-b`, W.answerBtn, go), go));
    }
    const rows = shown.map((it) => line(it.id, it.text, it.at, actBtn(`${it.id}-b`, it.button, it.act), it.act));
    if (items.length > 4) {
      rows.push(this.foldRow(t, "att-more", this.showAllAttention ? W.less : W.more(items.length - 4), this.showAllAttention,
        () => { this.showAllAttention = !this.showAllAttention; }));
    }
    const total = items.length + trusts.length + cards.length;
    // 没有问题卡片时高度是算得出来的（26 加每行 30），写成明确值并加 transition，出现、消失、多一行少一行时下面的内容滑过去
    const fixedH = expanded || trusts.length ? null : 26 + 30 * (qRows.length + shown.length) + (items.length > 4 ? 26 : 0) + 2;
    return v_flex().id("attention").flex_none().mx(10).mt(10).rounded(8).border(1)
      .when(fixedH != null, (el) => el.h(fixedH).overflow_hidden().transition("height", 160))
      .border_color(t.blocked + "55").bg(t.blocked + "14")
      .child(h_flex().h(26).px(10).items_center().text_size(11.5).font_medium().text_color(t.blocked)
        .child(div().flex_1().min_w(0).truncate().child(W.waitingTitle(total))).child(this.allButton(t)))
      .children(qRows).children(trusts.map((x) => this.trustCard(t, x))).children(rows);
  }

  // 左栏最上面「指挥手上的事」：没看过的在上（圆点），看过的折进「看过的 N」；挂了很久指挥又不在工作的，看过也拿出来放回上面（「!」）
  handView(t) {
    const items = this.handItems();
    if (!items.length) return null;
    const top = items.filter((x) => !x.seen || x.stale);
    const folded = items.filter((x) => x.seen && !x.stale);
    const unseen = items.filter((x) => !x.seen);
    const row = (it) => h_flex().id(`hand-${it.key}`).h(26).px(8).gap(6).rounded(7).items_center().flex_none().cursor_pointer()
      .hover((s) => s.bg(t.hover)).tooltip(W.handTip(it.text))
      .on_click((e, cx) => { if (!it.pending) this.markSeen([it.key]); it.act(); cx.notify(); })
      .child(h_flex().w(8).flex_none().items_center().justify_center()
        .child(it.stale ? div().text_size(11).font_semibold().text_color(t.ansi3).child("!") : it.seen ? div() : div().size(5).rounded_full().bg(t.accent)))
      .child(div().flex_1().min_w(0).truncate().text_size(12).text_color(it.seen && !it.stale ? t.dim : t.foreground).child(it.text))
      .child(it.pending ? div().text_size(11).text_color(t.dim).flex_none().child(W.sending)
        : it.edit ? div().id(`hand-edit-${it.key}`).text_size(11).text_color(t.dim).flex_none().cursor_pointer().hover((s) => s.text_color(t.foreground))
          .on_mouse_down("left", (_e, cx) => cx.stop_propagation())
          .on_click((e, cx) => { it.edit(); cx.notify(); }).child(W.changeAnswer)
        : it.at ? div().text_size(11).text_color(it.stale ? t.ansi3 : t.dim).flex_none().child(ago(it.at)) : div());
    const rows = [this.sectionTitle(t, W.handTitle(items.length), unseen.length
      ? div().id("hand-all").text_size(11).text_color(t.dim).cursor_pointer().hover((s) => s.text_color(t.foreground))
        .on_click((e, cx) => { this.markSeen(unseen.map((x) => x.key)); cx.notify(); }).child(W.markAll) : null)];
    rows.push(...top.map(row));
    if (folded.length) {
      rows.push(this.foldRow(t, "seen-fold", W.seenFold(folded.length), this.showSeen, () => { this.showSeen = !this.showSeen; }));
      if (this.showSeen) rows.push(...folded.map(row));
    }
    return v_flex().gap(2).children(rows);
  }

  // 成员 ---------------------------------------------------------------------

  cardView(t, { name, m, st }, narrow) {
    const ended = Boolean(this.meta?.ended);
    const isConductor = name === "conductor";
    const gone = st === "gone";
    const blocked = st === "blocked" && !ended;
    const unread = this.unreadMentions(name);
    const last = this.lastPostOf(name);
    const task = m.task ? this.taskById(m.task) : null;
    const picked = this.filter?.kind === "member" && this.filter.value === name;
    const hover = this.hovered === name;
    const model = [m.model, m.effort].filter(Boolean).join(" · ") || (isConductor ? "" : m.agent ?? "");
    const prog = this.programOf(m);
    const icon = prog?.icon
      ? (prog.tint ? svg(prog.icon).size(13).flex_none().text_color(t.muted) : image(prog.icon).size(13).flex_none()) : null;

    let line3 = "", line3Color = t.muted;
    if (ended) { line3 = last ? W.lastPost(last.seq) : W.neverPosted; line3Color = t.dim; }
    else if (st === "blocked") { line3 = W.dialogs[this.startupPrompt(m, st)?.kind] ?? W.dialogs.unknown; line3Color = t.blocked; }
    else if (st === "working") line3 = this.activityOf(m, name) || W.working;
    else if (st === "done") { line3 = W.justFinished; }
    else if (st === "idle") { line3 = W.idle; }
    else if (st === "gone") { line3 = W.termClosed; line3Color = t.dim; }
    else { line3 = W.noReport; line3Color = t.dim; }

    const iconBtn = (id, svgName, tip, act) => div().flex().id(`${id}-${name}`).size(20).flex_none().rounded(4).items_center().justify_center()
      .hover((s) => s.bg(t.raised)).tooltip(tip)
      .on_mouse_down("left", (_e, cx) => cx.stop_propagation())
      .on_click((e, cx) => { act(); cx.notify(); })
      .child(svg(`mods/workspace-chrome/${svgName}.svg`).size(13).text_color(t.muted));
    const line1Right = hover && m.terminal && !ended
      ? h_flex().gap(2).flex_none()
          .child(iconBtn("mfind", "search", W.hoverFind(name), () => this.setFilter("member", name)))
          .child(iconBtn("mterm", "terminal", W.hoverTerm, () => run("pane.focus", { terminal: m.terminal })))
      : div().text_size(11).text_color(t.dim).flex_none().child(last ? ago(last.time) : W.noPosts);

    // 头像框：底色表示状态（工作中、等你批准），声部图标的颜色跟着变；状态记号在第 3 行最前面的槽里
    const faceBg = ended ? t.raised : st === "working" ? t.working + "1f" : blocked ? t.blocked + "26" : t.raised;
    const faceColor = ended || gone ? t.muted : st === "working" ? t.working : blocked ? t.blocked : t.foreground;
    const face = div().flex().w(36).h(36).flex_none().rounded(8).bg(faceBg).items_center().justify_center()
      .when(gone && !ended, (el) => el.opacity(0.4))
      .child(this.avatar(t, name, 28, faceColor) ?? div());
    // 第 3 行前面 14×14 的槽：工作中是原生音柱，其余是单色小图标；终端不在了和不上报状态时留空，文字不左右跳
    let mark = null;
    if (!ended) {
      if (st === "working") mark = h_flex().items_end().gap(1.5).h(12).children([700, 950, 1200].map((period) =>
        div().w(2.5).rounded(1).bg(t.working).loop("height", { from: 4, to: 12, period })));
      else if (st === "blocked") mark = svg(`${ASSETS}state-fermata.svg`).size(14).text_color(t.blocked);
      else if (st === "done") mark = svg(`${ASSETS}state-done.svg`).size(14).text_color(t.done);
      else if (st === "idle") mark = svg(`${ASSETS}state-idle.svg`).size(14).text_color(t.idle ?? t.dim);
    }
    const markSlot = h_flex().w(14).h(14).flex_none().items_center().justify_center().child(mark ?? div());

    const lengthRow = !isConductor && !ended ? this.lengthView(t, name) : null;
    const line2 = isConductor
      ? (unread ? div().text_size(12).text_color(t.accent).truncate().child(W.unreadForIt(unread))
        : div().text_size(12).text_color(t.dim).truncate().child(this.historyNotice() ?? W.readAll))
      : task ? h_flex().gap(6).items_center()
        .child(div().text_size(11).font_medium().text_color(t.dim).flex_none().child(task.id))
        .child(div().text_size(12).text_color(t.muted).truncate().min_w(0).child(task.title))
        : div().h(16).text_size(12).text_color(t.dim).child(W.noTask); // 这一行始终占位，卡片高度不随有没有任务变化

    return h_flex().id(`m-${name}`).px(10).py(8).gap(10).items_start().rounded(7).border(1).flex_none()
      .border_color(blocked ? t.blocked + "66" : t.border)
      .bg(picked ? t.selected : blocked ? t.blocked + "14" : t.surface)
      .when(this.hoveredRow === name, (el) => el.bg(t.hover)) // 鼠标停在谱上它正在奏的音符上
      .hover((s) => s.bg(t.hover)).when(Boolean(m.terminal), (el) => el.cursor_pointer().tooltip(W.cardTip(name)))
      .on_hover((over, cx) => { if (over) this.hovered = name; else if (this.hovered === name) this.hovered = null; cx.notify(); })
      .on_click(() => this.peek(m.terminal))
      .child(face)
      .child(v_flex().flex_1().min_w(0).gap(3)
        .child(h_flex().h(18).gap(6).items_center()
          .child(div().text_size(12.5).font_semibold().flex_none().child(name))
          .child(isConductor ? this.chip(t, W.conductorTag, t.muted) : div())
          .child(icon ?? div())
          .child(!narrow && !isConductor && model ? div().text_size(11).text_color(t.dim).truncate().min_w(0).child(model) : div())
          .child(div().flex_1())
          .child(line1Right))
        .child(line2)
        .child(h_flex().gap(6).items_center()
          .child(markSlot)
          .child(div().flex_1().min_w(0).truncate().text_size(12).text_color(line3Color).child(line3))
          .child(!isConductor && unread ? this.chip(t, W.unreadChip(unread), t.accent) : div()))
        .children(lengthRow ? [lengthRow] : [])); // 没有这一行时不放占位，免得多出一个间距
  }

  // 成员卡第 4 行：对话有多长（context.json）。文件不存在时整行不画；读不到这位成员的写「-」。
  // 提醒线读这位成员自己的 limit（第一道）和 limit2（第二道）；旧文件没有时用顶层的 limit 当第一道。
  // 越过第一道：换成 ansi3，写「偏长，可以考虑换人」；越过第二道：同样的颜色加粗，写「很长，最好现在换人」。不用红色：换不换人由指挥决定（Q-18）。
  // 右端一根 40 像素的细条：满格是第二道线（没有就是第一道），有两道线时在第一道的位置画一道刻度。
  lengthView(t, name) {
    const c = this.context;
    if (!c || typeof c !== "object") return null;
    const e = c.members?.[name];
    const pos = (v) => Number(v) > 0 ? Number(v) : 0;
    const limit = e && "limit" in e ? pos(e.limit) : pos(c.limit);
    const limit2 = e ? pos(e.limit2) : 0;
    const n = typeof e?.tokens === "number" ? e.tokens : null;
    const row = h_flex().id(`len-${name}`).h(16).gap(6).items_center();
    const slot = div().w(14).flex_none(); // 和第 3 行的状态记号槽对齐
    if (n == null) {
      return row.tooltip(W.ctxUnknownTip(name)).child(slot)
        .child(div().flex_1().min_w(0).truncate().text_size(11).text_color(t.dim).child(W.ctxLen("-")));
    }
    const level = limit2 && n > limit2 ? 2 : limit && n > limit ? 1 : 0;
    const color = level ? t.ansi3 : t.dim;
    const at = e.measured_at ? ago(e.measured_at) : "";
    const full = limit2 || limit;
    const text = div().flex_1().min_w(0).truncate().text_size(11).text_color(color)
      .child(level === 2 ? `${W.ctxLen(W.num(n))} · ${W.ctxTooLong}` : level ? `${W.ctxLen(W.num(n))} · ${W.ctxLong}` : W.ctxLen(W.num(n)));
    if (level === 2) text.font_medium();
    const meter = full ? div().relative().w(40).h(4).flex_none().rounded(2).bg(t.border).overflow_hidden()
      .child(div().h(4).rounded(2).w(Math.max(2, Math.round(40 * Math.min(1, n / full)))).bg(level ? t.ansi3 : t.muted))
      .child(limit2 && limit && limit < limit2 ? div().absolute().left(Math.round(40 * limit / limit2)).top(0).w(1).h(4).bg(t.chrome) : div()) : div();
    return row.tooltip(W.ctxTip(name, W.num(n), e.calls ?? 0, e.compactions ?? 0, at, limit ? W.num(limit) : "", limit2 ? W.num(limit2) : ""))
      .child(slot).child(text).child(meter);
  }

  rosterView(t, narrow) {
    const list = this.sortedMembers();
    const gone = Object.entries(this.members).filter(([, m]) => m.dismissed);
    const rows = [this.sectionTitle(t, W.membersTitle(list.length))];
    rows.push(...list.map((x) => this.cardView(t, x, narrow)));
    if (list.length <= 1) rows.push(div().text_size(12).text_color(t.dim).px(2).child(W.noMembers));
    if (gone.length) {
      rows.push(this.foldRow(t, "gone-fold", W.leftFold(gone.length), this.showGone, () => { this.showGone = !this.showGone; }));
      if (this.showGone) {
        for (const [n] of gone) {
          const last = this.lastPostOf(n);
          rows.push(h_flex().h(26).px(8).gap(6).items_center().text_size(11.5).text_color(t.dim)
            .child(this.voiceOf(n) ? svg(`${ASSETS}${this.voiceOf(n)}`).size(16).flex_none().text_color(t.dim) : div())
            .child(div().child(n))
            .child(div().child(last ? W.leftRow(last.seq) : W.left)));
        }
      }
    }
    return v_flex().gap(6).children(rows);
  }

  // 任务：一条谱线，一个任务一个音符 ------------------------------------------------

  taskGlyph(t, state) {
    const slot = h_flex().w(14).flex_none().items_center().justify_center();
    if (state === "open") return slot.child(div().size(9).rounded_full().border(1.5).border_color(t.dim));
    if (state === "claimed") return slot.child(div().flex().size(9).rounded_full().border(1.5).border_color(t.working).items_center().justify_center()
      .child(div().size(3).rounded_full().bg(t.working)));
    if (state === "reported") return slot.child(div().size(9).rounded_full().bg(t.accent));
    if (state === "returned") return slot.child(div().size(9).rounded_full().bg(t.ansi3));
    if (state === "dropped") return slot.child(div().w(9).h(1.5).rounded_full().bg(t.dim)); // 作废：一道短横
    return slot.child(svg("mods/workspace-chrome/circle-check.svg").size(12).text_color(t.done));
  }

  // 悬停提示里的整句
  taskSentence(k) {
    return W.sentence(k, k.owner ?? W.aMember);
  }

  // 悬停提示：整句加上点了会去哪、有多少条
  taskTip(k) {
    return W.taskTip(this.taskSentence(k), this.derived().perTask.get(k.id) ?? 0);
  }

  taskRow(t, k) {
    const picked = this.filter?.kind === "task" && this.filter.value === k.id;
    const waiting = k.state === "dropped" ? [] : (k.blocked_by ?? []).filter((id) => !["accepted", "dropped"].includes(this.taskById(id)?.state));
    return h_flex().id(`t-${k.id}`).h(28).px(8).gap(7).rounded(7).items_center().flex_none().cursor_pointer()
      .bg(picked ? t.selected : t.chrome).hover((s) => s.bg(t.hover)).tooltip(this.taskTip(k))
      .on_click((e, cx) => { this.setFilter("task", k.id); cx.notify(); })
      .child(this.taskGlyph(t, k.state))
      .child(div().w(36).flex_none().text_size(11).font_medium().text_color(t.dim).child(k.id))
      .child(div().flex_1().min_w(0).truncate().text_size(12).text_color(k.state === "accepted" || k.state === "dropped" ? t.muted : t.foreground).child(k.title))
      .child(waiting.length ? div().text_size(11).text_color(t.dim).flex_none().child(W.waitsFor(waiting)) : div())
      .child(div().text_size(11).text_color(t.dim).flex_none().child(k.owner ?? W.unassigned))
      .child(k.state === "reported" ? this.chip(t, W.rowToCheck, t.accent) : k.state === "returned" ? this.chip(t, W.state.returned, t.ansi3) : div());
  }

  // 音符的颜色只表示状态
  noteColor(t, state) {
    return state === "accepted" ? t.done + "80" : state === "reported" ? t.accent : state === "claimed" ? t.working
      : state === "returned" ? t.ansi3 : t.dim;
  }

  // 摆一个谱上的符号（GLYPHS）：符头中心放在 (cx, cy)，符头高 hh。返回绝对定位的元素，坐标相对于父元素
  glyph(name, cx, cy, hh, color) {
    const g = GLYPHS[name];
    const k = hh / g.HH;
    const size = g.L * k;
    return div().absolute().left(cx - g.hx * k).top(cy - g.hy * k).w(size).h(size).child(svg(`${ASSETS}${g.file}`).size(size).text_color(color));
  }

  // 升号：被退回的任务前面的记号。单色 svg（assets/mark-sharp.svg），不依赖字体
  sharp(color, left, top, size = 7) {
    return div().absolute().left(left).top(top).w(size).h(size).child(svg(`${ASSETS}mark-sharp.svg`).size(size).text_color(color));
  }

  // 图例里的小音符：和谱上同一种符号
  noteMini(t, state) {
    const color = this.noteColor(t, state);
    const box = div().relative().w(state === "returned" ? 17 : 12).h(16).flex_none();
    if (state === "accepted") return box.child(this.glyph("eighth", 4, 12, 3.6, color));
    if (state === "reported") return box.child(this.glyph("quarter", 4, 12, 4.4, color));
    if (state === "claimed") return box.child(this.glyph("half", 4, 12, 4.4, color));
    if (state === "returned") return box.child(this.sharp(color, 0, 8.5, 6)).child(this.glyph("half", 9, 12, 4.4, color));
    return box.child(this.glyph("whole", 5, 11, 4, color));
  }

  // 任务的谱（「奏到这里」的画法）：一行五线谱，左边一个高音谱号。
  // 左段是已经奏过的：已通过的任务按编号排，小、淡、密，四个一组用横梁连起来，组和组之间空一点；
  // 一道黄色竖线标出「现在」；右边是正在奏的：正在做、做完了等检查、退回修改的任务，正常大小、亮色，
  // 顺序和下面的成员卡一样，每个音符正下方是它那位成员的乐器图标，所以从音符往下看就对上了成员卡；
  // 最右是还没人接的，空心全音符，在中间那条线上。
  // 音高：由任务编号决定（MELODY），和 ens play 奏出来的是同一段旋律；和成员无关。颜色只表示状态。
  // 放不下时：先把已奏过的排密（最密 3 像素一个）；还放不下，没人接的超过 3 个就收进一对反复记号，上面写「×N」；
  // 再放不下，最早的几组已通过收进反复记号（里面画第一组的四个音，上面写「×组数」）。点反复记号在谱下面展开清单。
  // 鼠标停在音符上，对应的成员卡高亮；停在成员卡上，其余正在奏的音符变淡。收起的任务不建元素。
  staffView(t, width) {
    const S = 5; // 线间距
    const Y0 = 16; // 第五线（最上面一条）的高度，上面留给符干和「×N」
    const lineY = (p) => Y0 + 4 * S - p * S / 2; // 谱上位置 p 的高度，0 是第一线
    const { byId, sorted: byNumber } = this.derived();
    const live = byNumber.filter((k) => k.state !== "dropped");
    const played = live.filter((k) => k.state === "accepted");
    const order = new Map(this.sortedMembers().map(({ name }, i) => [name, i]));
    const playing = live.filter((k) => k.state === "claimed" || k.state === "reported" || k.state === "returned");
    // 正在奏的按成员分列：一位成员一列，顺序和成员卡一样；已离场的成员留下的合成最后一列。一列画一个音符，
    // 符号取这一列里最要紧的状态（退回 > 正在做 > 待检查），手上不止一件时在乐器图标下面写「×件数」
    const cols = new Map();
    for (const k of playing) {
      const here = k.owner && this.members[k.owner] && !this.members[k.owner].dismissed;
      const key = here ? k.owner : "~left";
      if (!cols.has(key)) cols.set(key, { key, owner: here ? k.owner : null, tasks: [] });
      cols.get(key).tasks.push(k);
    }
    const RANK = { returned: 0, claimed: 1, reported: 2 };
    const columns = [...cols.values()].sort((a, b) => (order.get(a.owner) ?? 99) - (order.get(b.owner) ?? 99));
    for (const c of columns) c.state = c.tasks.map((k) => k.state).sort((a, b) => RANK[a] - RANK[b])[0];
    const waiting = live.filter((k) => k.state === "open");
    const pitch = pitchOf;

    const CLEF_H = 34; // 谱号高度，上下各伸出谱外一点
    const clefW = CLEF_H * 186 / 483;
    const REP = 21 * 207 / 445; // 反复记号的宽度（高度和五条线一样）
    const OPEN = 7.5, GAP = 2.5, MIN = 3, MAX = 5.5;
    const BLOCK_ACC = 2 * REP + 4 * 4 + 10; // 收起的已通过：反复记号里画四个音
    const BLOCK_OPEN = 2 * REP + 14; // 收起的没人接：反复记号里画一个全音符
    const X0 = clefW + 6;
    const avail = width - X0 - 4;
    const NOW = Math.max(17, Math.min(22, avail * 0.45 / Math.max(1, columns.length))); // 正在奏的每列的宽度：人多时收窄，最窄 17（图标 16）
    const groups = [];
    for (let i = 0; i < played.length; i += 4) groups.push(played.slice(i, i + 4));
    const nowW = columns.length ? columns.length * NOW + 8 : 6;
    let fold = 0;
    let openFold = false;
    const need = () => {
      const n = played.length - fold * 4;
      const g = groups.length - fold;
      return n * MIN + Math.max(0, g - 1) * GAP + (fold ? BLOCK_ACC : 0) + nowW + (openFold ? BLOCK_OPEN : waiting.length * OPEN);
    };
    if (need() > avail && waiting.length > 3) openFold = true;
    while (need() > avail && fold < groups.length - 1) fold++;
    const restN = played.length - fold * 4;
    const restG = groups.length - fold;
    const room = avail - nowW - (openFold ? BLOCK_OPEN : waiting.length * OPEN) - (fold ? BLOCK_ACC : 0) - Math.max(0, restG - 1) * GAP;
    const step = Math.max(MIN, Math.min(MAX, restN ? room / restN : MAX));
    const multi = columns.some((c) => c.tasks.length > 1);
    const H = columns.length ? Y0 + 4 * S + 8 + 16 + (multi ? 12 : 2) : Y0 + 4 * S + 8; // 有「×件数」时图标下面多一行

    const score = div().id("staff").relative().w(width).h(H).flex_none();
    for (let i = 0; i < 5; i++) score.child(div().absolute().left(0).top(Y0 + i * S).w(width).h(1).bg(t.border));
    score.child(this.glyph("clef", clefW / 2, Y0 - 7.5 + CLEF_H / 2, CLEF_H, t.dim));
    let listOf = null;
    const accColor = this.noteColor(t, "accepted");
    const HEAD = 3.2; // 已奏过的符头高度
    const headW = HEAD * 270 / 221;

    // 一组已奏过的音：每个音一个元素（悬停提示、点了只看它的帖子），横梁单独一个元素
    const group = (ks, x0, dx, key, click) => {
      const xs = ks.map((_, i) => x0 + dx * (i + 0.5));
      const top = Math.min(...ks.map((k) => lineY(pitch(k)))) - 9;
      ks.forEach((k, i) => {
        const cy = lineY(pitch(k));
        const el = div().id(`${key}-${k.id}`).absolute().left(xs[i] - dx / 2).top(0).w(dx).h(Y0 + 4 * S + 6).transition("left", 200);
        if (click) el.cursor_pointer().tooltip(this.taskTip(k)).on_click((e, cx) => { this.setFilter("task", k.id); cx.notify(); });
        if (ks.length === 1) el.child(this.glyph("eighth", dx / 2, cy, HEAD, accColor)); // 落单的一个：带符尾的八分音符
        else el.child(this.glyph("head", dx / 2, cy, HEAD, accColor)).child(div().absolute().left(dx / 2 + headW / 2 - 1).top(top).w(1).h(cy - top).bg(accColor));
        score.child(el);
      });
      if (ks.length > 1) score.child(div().id(`beam-${key}-${ks[0].id}`).absolute().left(xs[0] + headW / 2 - 1).top(top).w(xs[xs.length - 1] - xs[0] + 1).h(1.6).bg(accColor).transition("left", 200));
    };

    // 反复记号收起的一段：key 是展开清单用的名字；inner 画里面的音
    const block = (key, w, tip, count, tasks, tint, inner) => {
      const open = this.staffOpen === key;
      const el = div().id(`staff-${key}`).absolute().left(x).top(0).w(w).h(Y0 + 4 * S + 6).cursor_pointer().tooltip(tip)
        .on_click((e, cx) => { this.staffOpen = open ? null : key; this.staffPage = 1; cx.notify(); })
        .child(this.glyph("repeatStart", REP / 2, Y0 + 2 * S, 4 * S + 1, open ? t.foreground : tint))
        .child(this.glyph("repeatEnd", w - REP / 2, Y0 + 2 * S, 4 * S + 1, open ? t.foreground : tint))
        .child(div().flex().absolute().left(0).top(-2).w(w).h(10).items_center().justify_center().text_size(9).line_height(10).font_medium()
          .text_color(open ? t.foreground : t.muted).child(W.staffTimes(count)));
      inner(el);
      score.child(el);
      if (open) listOf = tasks;
    };

    let x = X0;
    if (fold) {
      const first = groups[0];
      block("acc", BLOCK_ACC, W.staffBlockTip(fold * 4), fold, groups.slice(0, fold).flat(), accColor, (el) => {
        const top = Math.max(9, Math.min(...first.map((k) => lineY(pitch(k)))) - 6);
        first.forEach((k, i) => {
          const cx = REP + 5 + i * 4 + 2;
          const cy = lineY(pitch(k));
          el.child(this.glyph("head", cx, cy, 2.8, accColor)).child(div().absolute().left(cx + 1).top(top).w(1).h(cy - top).bg(accColor));
        });
        el.child(div().absolute().left(REP + 5 + 2 + 1).top(top).w(13).h(1.4).bg(accColor));
      });
      x += BLOCK_ACC;
    }
    groups.slice(fold).forEach((g, i) => {
      if (i) x += GAP;
      group(g, x, step, "note", true);
      x += g.length * step;
    });

    if (columns.length) {
      x += 4;
      score.child(div().absolute().left(x).top(Y0 - 6).w(1).h(4 * S + 12).bg(t.working + "99")); // 现在
      x += 4;
      const focus = this.hovered && cols.has(this.hovered) ? this.hovered : this.hoveredRow;
      for (const c of columns) {
        const one = c.tasks.length === 1 ? c.tasks[0] : null;
        const base = this.noteColor(t, c.state);
        const color = focus && c.owner !== focus ? base + "59" : base;
        const cy = lineY(pitch(c.tasks[0]));
        const voice = c.owner ? this.voiceOf(c.owner) ?? "voice-none.svg" : "event-leave.svg";
        const tip = one ? this.taskTip(one) : W.colTip(c.tasks.map((k) => this.taskSentence(k)), c.owner);
        const el = div().id(`now-${c.key}`).absolute().left(x).top(0).w(NOW).h(H).cursor_pointer().transition("left", 200).tooltip(tip)
          .on_click((e, cx) => { if (one) this.setFilter("task", one.id); else if (c.owner) this.setFilter("member", c.owner); cx.notify(); })
          .on_hover((over, cx) => { if (over) this.hoveredRow = c.owner; else if (this.hoveredRow === c.owner) this.hoveredRow = null; cx.notify(); })
          .child(this.glyph(c.state === "reported" ? "quarter" : "half", NOW / 2, cy, 6, color))
          .child(div().absolute().left(NOW / 2 - 6.5).top(Y0 + 4 * S + 8).w(16).h(16).child(svg(`${ASSETS}${voice}`).size(16).text_color(color)));
        if (c.state === "returned") el.child(this.sharp(color, NOW / 2 - 12, cy - 3.5));
        if (!one) el.child(div().flex().absolute().left(0).top(Y0 + 4 * S + 8 + 17).w(NOW).h(9).items_center().justify_center()
          .text_size(9).line_height(9).font_medium().text_color(t.muted).child(W.staffTimes(c.tasks.length)));
        score.child(el);
        x += NOW;
      }
    } else if (played.length && !waiting.length) { // 全部奏完：终止线，一细一粗
      x += 3;
      score.child(div().absolute().left(x).top(Y0).w(1).h(4 * S + 1).bg(accColor)).child(div().absolute().left(x + 3).top(Y0).w(3).h(4 * S + 1).bg(accColor));
      x += 6;
    } else x += 6;

    if (openFold) {
      block("open", BLOCK_OPEN, W.staffOpenTip(waiting.length), waiting.length, waiting, t.dim,
        (el) => el.child(this.glyph("whole", BLOCK_OPEN / 2, lineY(pitch(waiting[0])), 4.4, t.dim)));
    } else {
      for (const k of waiting) {
        score.child(div().id(`note-${k.id}`).absolute().left(x).top(0).w(OPEN).h(Y0 + 4 * S + 6).cursor_pointer().transition("left", 200)
          .tooltip(this.taskTip(k)).on_click((e, cx) => { this.setFilter("task", k.id); cx.notify(); })
          .child(this.glyph("whole", OPEN / 2, lineY(pitch(k)), 4.4, t.dim)));
        x += OPEN;
      }
    }

    // 展开的清单：收进反复记号的那些，每次 20 条
    if (!listOf) return score;
    const sorted = [...listOf].sort(byId);
    const shown = sorted.slice(0, 20 * (this.staffPage || 1));
    const list = v_flex().gap(2).mt(4).children(shown.map((k) => this.taskRow(t, k)));
    if (shown.length < sorted.length) list.child(this.foldRow(t, "staff-page", W.staffPageMore(Math.min(20, sorted.length - shown.length)), false, () => { this.staffPage = (this.staffPage || 1) + 1; }));
    return v_flex().child(score).child(list);
  }

  // 任务小节的上半：标题（已通过几项 / 共几项）、谱、图例（常显）。没有任务时只有标题和一句话。
  // 每个数只出现一次：总数只在标题里；各状态有几项放在图例的悬停提示里。
  tasksView(t, width) {
    const live = this.liveTasks();
    const counts = {};
    for (const k of live) counts[k.state] = (counts[k.state] ?? 0) + 1;
    const total = live.length;
    // 演奏按钮（三角形图标）：点一下运行 ens play；按住不放 0.45 秒（或点右键）打开选乐器的一行。
    // 选乐器是有意藏起来的功能（用户定的）：悬停提示和 README 都不提它。演奏完之前不能再点，图标变成工作中的颜色。
    // 播放失败（别的系统、旧版 ens）时按钮只是恢复原样
    const play = !total ? div() : div().id("staff-play").flex().items_center().justify_center().w(18).h(18).rounded(4)
      .bg(this.pickerOpen ? t.hover : "#00000000")
      .child(svg(`${ASSETS}action-play.svg`).size(12).text_color(this.playing ? t.working : t.dim));
    if (total) play.tooltip(this.playing ? W.playing : W.playTip);
    if (total && !this.playing) {
      play.cursor_pointer().hover((s) => s.bg(t.hover))
        .on_mouse_down("left", (e, cx) => {
          const token = this.pressToken = (this.pressToken ?? 0) + 1;
          this.longPress = false;
          cx.timer.after(450, (cx) => {
            if (this.pressToken !== token) return; // 已经松手了
            this.longPress = true;
            this.openPicker(cx);
          });
        })
        .on_mouse_up("left", (e, cx) => {
          this.pressToken = (this.pressToken ?? 0) + 1;
          if (this.longPress) { this.longPress = false; return; }
          if (this.pickerOpen) { this.pickerOpen = false; cx.notify(); return; } // 选乐器的一行开着时，再点一下是收起
          this.playStaff(cx);
        })
        .on_mouse_down("right", (e, cx) => { if (this.pickerOpen) { this.pickerOpen = false; cx.notify(); } else this.openPicker(cx); });
    }
    const share = div().id("staff-share").flex().items_center().justify_center().w(18).h(18).rounded(4)
      .tooltip(this.shareTooltip(W))
      .child(svg(`${ASSETS}action-share.svg`).size(12).text_color(this.shareError ? t.blocked : this.sharing ? t.working : t.dim));
    if (!this.sharing) share.cursor_pointer().hover((s) => s.bg(t.hover))
      .on_mouse_down("left", (e, cx) => {
        const token = this.sharePress = {};
        cx.timer.after(450, (cx) => {
          if (this.sharePress !== token) return;
          this.sharePress = null;
          this.toggleSharePicker(cx);
        });
      })
      .on_mouse_up("left", (e, cx) => {
        if (!this.sharePress) return;
        this.sharePress = null;
        this.shareStaff(cx);
      })
      .on_mouse_down("right", (e, cx) => { this.sharePress = null; this.toggleSharePicker(cx); });
    const rows = [this.sectionTitle(t, W.tasks, h_flex().gap(6).items_center().child(play).child(total ? share : div())
      .child(div().text_size(11).text_color(t.dim).child(W.passedOf(counts.accepted ?? 0, total))))];
    if (!total) return v_flex().gap(6).children([...rows, div().text_size(12).text_color(t.dim).px(2).child(W.noTasks)]);
    if (this.sharePicker && !this.sharing) rows.push(this.sharePickerView(t));
    if (this.pickerOpen && !this.playing) rows.push(this.pickerView(t));
    rows.push(this.staffView(t, width));
    // 图例：只列谱上出现了的音符，小音符加两三个字；完整的说法和件数在悬停提示里
    const legend = ["accepted", "reported", "claimed", "returned", "open"].filter((s) => counts[s]);
    rows.push(h_flex().gap(8).text_size(11).text_color(t.dim).flex_wrap().children(legend.map((s) =>
      h_flex().id(`legend-${s}`).gap(2).items_center().tooltip(W.legendTip(W.state[s], counts[s])).child(this.noteMini(t, s)).child(W.legend[s]))));
    return v_flex().gap(4).children(rows);
  }

  // 任务列表：按编号排，状态变了不换位置（已通过的折叠在最后）。左栏里默认折成一行，展开状态存在 localStorage 的 tasks.open；窄窗口的「任务」页签总是展开。
  taskListView(t, alwaysOpen) {
    if (!this.tasks.length) return null;
    const open = alwaysOpen || this.taskListOpen;
    const rows = [];
    if (!alwaysOpen) {
      rows.push(this.foldRow(t, "tasklist-fold", W.taskListFold(this.liveTasks().length), this.taskListOpen, () => {
        this.taskListOpen = !this.taskListOpen;
        try { localStorage.setItem("tasks.open", this.taskListOpen ? "1" : "0"); } catch { /* 只在这次打开里有效 */ }
      }));
    }
    if (open) {
      const byNumber = this.derived().sorted; // 按编号排好的全部任务
      for (const k of byNumber.filter((x) => x.state !== "accepted" && x.state !== "dropped")) rows.push(this.taskRow(t, k));
      const acc = byNumber.filter((x) => x.state === "accepted");
      if (acc.length) {
        rows.push(this.foldRow(t, "acc-fold", W.passedFold(acc.length), this.showAccepted, () => { this.showAccepted = !this.showAccepted; }));
        if (this.showAccepted) for (const k of acc) rows.push(this.taskRow(t, k));
      }
      const dropped = byNumber.filter((x) => x.state === "dropped");
      if (dropped.length) {
        rows.push(this.foldRow(t, "drop-fold", W.droppedFold(dropped.length), this.showDropped, () => { this.showDropped = !this.showDropped; }));
        if (this.showDropped) for (const k of dropped) rows.push(this.taskRow(t, k));
      }
    }
    return v_flex().gap(4).children(rows);
  }

  // 动态（帖子流） -----------------------------------------------------------------

  // 正文变成 markdown：代码以外的 #序号 和任务编号做成 ens: 链接，单个换行变硬换行
  markdownOf(text) {
    const memo = this.derived().md; // 结果只取决于正文和看板上有哪些帖子、任务，数据不变就复用
    const known = memo.get(text);
    if (known !== undefined) return known;
    const hasPost = (n) => n > 0 && n <= this.totalPosts();
    const link = (s) => s.replace(/#(\d+)|\b(E-\d+)\b/g, (all, n, id) => {
      if (n) return hasPost(Number(n)) ? `[#${n}](ens:post/${n})` : all;
      return this.taskById(id) ? `[${id}](ens:task/${id})` : all;
    });
    const md = text.split(/(```[\s\S]*?```|`[^`\n]*`)/g).map((part, i) => i % 2 ? part : link(part).replace(/\n(?!\n)/g, "  \n")).join("");
    memo.set(text, md);
    return md;
  }

  // 用系统默认的方式打开链接。想指定浏览器：共享状态 ensemble.browser，或状态根目录下的 browser 文件（一行，浏览器的应用名，例如 Safari），有值就用 open -a <应用名>。
  openUrl(url) {
    const fromShared = shared("ensemble.browser");
    const run_ = async (name) => { await exec("open", name ? ["-a", name, url] : [url]); };
    if (typeof fromShared === "string" && fromShared.trim()) { run_(fromShared.trim()); return; }
    readTextFile(`${this.root}/browser`).then((text) => run_((text ?? "").trim()), () => run_(""));
  }

  // 看板一共多少条：标题栏和筛选时工具行都用它
  totalPosts() {
    return this.posts.length ? this.posts[this.posts.length - 1].seq : 0;
  }

  // 默认显示几行、几个字：需要人决定和没人在动 6 行，新任务 2 行，其余 3 行；点了某位成员而它还没看的帖子按 6 行
  foldLimit(p) {
    const tag = tagOf(p);
    if (tag === "handoff") return [3, 320]; // 实际画法见 bodyView：标题加前两行
    const waiting = (p.mentions ?? []).some((n) => (this.members[n]?.last_read_seq ?? 0) < p.seq);
    if (waiting || tag === "blocked" || tag === "stall") return [6, 480];
    if (tag === "done" || tag === "checkpoint" || tag === "returned" || p.kind === "return") return [3, 240];
    return [2, 160]; // 新任务和没有标记的普通帖子
  }

  // [context] 提醒和交接请求的原文是写给 agent 的（交接请求总是英文），界面上先画一句用户看得懂的话，原文点「显示原文」再看
  summaryOf(p) {
    if (p.kind === "handoff_request") return W.handoffAsk(p.agent, p.member ?? (p.mentions ?? [])[0] ?? "");
    if (isScribe(p.agent) && tagOf(p) === "context") {
      const c = contextNote(p);
      if (c) return (c.second ? W.ctxPost2 : W.ctxPost)(c.name, W.num(c.tokens), W.num(c.limit));
    }
    return null;
  }

  bodyView(t, p, body, full = false) {
    const lines = body.split("\n");
    const [limit, chars] = this.foldLimit(p);
    const summary = this.summaryOf(p);
    const handoff = tagOf(p) === "handoff";
    const expanded = full || this.open.has(p.seq);
    let long = Boolean(summary) || lines.length > limit || body.length > chars;
    let shown = body;
    if (summary && !expanded) shown = summary;
    else if (handoff && !expanded) { // 交接说明：标题（第一行，加粗）加后面两行，空行不算
      const rest = lines.map((x) => x.trimEnd()).filter((x) => x.trim());
      const title = (rest.shift() ?? "").replace(/^#+\s*/, "").replace(/\*\*/g, "");
      const two = rest.slice(0, 2).map((x) => x.replace(/^#+\s*/, "")).join("\n"); // 折叠时小节标题按普通的一行画，不放大
      long = rest.length > 2 || two.length > chars;
      shown = `**${title}**` + (two ? "\n" + (long ? foldText(two + "\n", 2, chars) : two) : "");
    } else if (long && !expanded) shown = foldText(body, limit, chars);
    const view = TextView.markdown(`p-${p.seq}-body`, this.markdownOf(shown)).raw_html(false).selectable(true).scrollable(false)
      .on_link_click((url, cx) => {
        if (url.startsWith("ens:post/")) this.lookupPost(Number(url.slice(9)), cx);
        else if (url.startsWith("ens:task/")) this.setFilter("task", url.slice(9));
        else if (/^https?:\/\//i.test(url)) this.openUrl(url); // 帖子是 agent 写的：只放行 http(s)
        cx.notify();
      });
    return v_flex().gap(3)
      .child(div().text_size(12.5).text_color(isScribe(p.agent) ? t.muted : t.foreground).child(view))
      .child(long && !full ? div().id(`pe-${p.seq}`).text_size(11).text_color(t.accent).cursor_pointer()
        .on_click((e, cx) => { expanded ? this.open.delete(p.seq) : this.open.add(p.seq); cx.notify(); })
        .child(expanded ? W.less : summary ? W.showOriginal : lines.length > limit ? W.showAll(lines.length) : W.showFull) : div());
  }

  // 事件行：入场、通过、离场。没有帖子头，一行高 24。showMeta 为假时不画序号和时间（入场那一行不占序号）。
  eventRow(t, id, icon, text, p, act, tip) {
    return h_flex().id(id).h(24).px(12).gap(8).items_center().rounded(5)
      .bg(p && this.highlight === p.seq ? t.selected : t.background)
      .when(Boolean(act), (el) => el.cursor_pointer().hover((s) => s.bg(t.hover)).tooltip(tip ?? "")
        .on_click((e, cx) => { act(cx); cx.notify(); }))
      .when(!act && Boolean(tip), (el) => el.tooltip(tip))
      .child(h_flex().w(16).flex_none().items_center().justify_center().child(icon ?? div()))
      .child(div().flex_1().min_w(0).truncate().text_size(11.5).text_color(t.dim).child(text))
      .child(p ? div().text_size(11).text_color(t.dim).flex_none().child(`#${p.seq}  ${clock(p.time)}`) : div());
  }

  // 事件帖子只画一行。
  eventOf(t, p) {
    if (p.kind === "share_request") {
      return this.eventRow(t, `p-${p.seq}`, svg(`${ASSETS}action-share.svg`).size(14).text_color(t.dim), W.shareAsk, p);
    }
    if (p.kind === "reopen") {
      const icon = svg(`${ASSETS}event-enter.svg`).size(16).text_color(t.muted);
      return this.eventRow(t, `p-${p.seq}`, icon, p.text, p);
    }
    if (p.kind === "withdraw") {
      return this.eventRow(t, `p-${p.seq}`, null, p.text, p);
    }
    if (p.kind === "conductor_back") {
      return this.eventRow(t, `p-${p.seq}`, null, W.conductorBack, p);
    }
    if (p.kind === "accept" || tagOf(p) === "accepted") {
      const icon = svg(`${ASSETS}event-pass.svg`).size(16).text_color(t.done);
      return this.eventRow(t, `p-${p.seq}`, icon, W.passEvent(p.task ?? stripLead(p.text)), p);
    }
    if (p.kind === "trust") {
      const name = p.member ?? (p.mentions ?? [])[0] ?? p.agent;
      return this.eventRow(t, `p-${p.seq}`, svg(`${ASSETS}event-pass.svg`).size(16).text_color(t.done), W.trustEvent(name, p.cwd ?? stripLead(p.text), Boolean(p.automatic)), p);
    }
    if (p.kind === "error") { // 拒绝信任之后成员入场失败
      return this.eventRow(t, `p-${p.seq}`, svg(`${ASSETS}event-leave.svg`).size(16).text_color(t.blocked), stripLead(p.text).split("\n")[0], p);
    }
    if (p.kind === "rotate") { // 换人：同名的新成员接手，旧对话随旧终端结束。点一下跳到交接说明
      const r = rotateNote(p);
      // 读得出格式时以它为准（「交接说明 无」就是没有）；读不出时退到这位成员在它之前发的最后一份交接说明
      const note = r.parsed ? r.note : [...this.posts].reverse().find((q) => q.seq < p.seq && q.agent === r.name && tagOf(q) === "handoff")?.seq ?? null;
      const text = r.parsed || r.name ? W.rotateEvent(r.name, r.from, r.to, note) : stripLead(p.text).split("\n")[0];
      const jump = note && note <= this.totalPosts() ? (cx) => this.lookupPost(note, cx) : null;
      return this.eventRow(t, `p-${p.seq}`, svg(`${ASSETS}event-enter.svg`).size(16).text_color(t.muted), text, p, jump, W.rotateTip);
    }
    if (p.kind === "limits" || (isScribe(p.agent) && tagOf(p) === "limits")) { // 提醒线变了：一行，新旧值；两道线的全部数值和原因在悬停提示里
      const l = limitsNote(p);
      const num = (s) => /^\d+$/.test(s) ? W.num(Number(s)) : s;
      const icon = svg(`${ASSETS}state-playing.svg`).size(14).text_color(t.dim);
      if (!l) return this.eventRow(t, `p-${p.seq}`, icon, stripLead(p.text).split("\n")[0], p);
      const second = l.a === l.b;
      const text = W.limitsEvent(l.key, num(second ? l.c : l.a), num(second ? l.d : l.b), second);
      return this.eventRow(t, `p-${p.seq}`, icon, text, p, null, W.limitsTip(num(l.a), num(l.b), num(l.c), num(l.d), l.why));
    }
    if (p.kind === "dismiss") {
      const name = stripLead(p.text).split(/\s/)[0];
      const f = this.voiceOf(name);
      return this.eventRow(t, `p-${p.seq}`, svg(`${ASSETS}event-leave.svg`).size(16).text_color(t.dim), W.leaveEvent(name), p);
    }
    return null;
  }

  // 任务说明点名的成员 X，如果在这之前没被点过名、也没发过帖，就在它前面画一行「X 入场」
  entryRow(t, p, first) {
    if (p.kind !== "brief") return null;
    const x = (p.mentions ?? [])[0];
    if (!x || first[x] !== p.seq) return null;
    const f = this.voiceOf(x);
    return this.eventRow(t, `entry-${p.seq}`, svg(`${ASSETS}event-enter.svg`).size(16).text_color(t.muted), W.enterEvent(x, p.task), null);
  }

  postView(t, p) {
    const ev = this.eventOf(t, p);
    if (ev) return ev;
    const asking = p.kind === "question";
    const answering = p.kind === "answer";
    const mine = p.agent === "conductor" || answering;
    const scribe = isScribe(p.agent);
    const tag = tagOf(p);
    const answeredQ = asking && this.posts.some((a) => a.kind === "answer" && a.q === p.q && a.seq > p.seq);
    const withdrawnQ = asking && this.posts.some((a) => a.kind === "withdraw" && a.q === p.q && a.seq > p.seq);
    const info = asking ? (withdrawnQ ? [W.qWithdrawnTag(p.q), "muted"] : answeredQ ? [W.qAnsweredTag(p.q), "muted"] : [W.qTag(p.q), "blocked"]) : answering ? [W.aTag(p.q), "accent"] : tag && TAGS[tag] ? [W.tags[tag], TAGS[tag]] : null;
    const body = stripLead(p.text);
    const hit = this.highlight === p.seq;
    const mentions = asking ? [W.you] : p.mentions ?? [];
    const targets = mentions.map((n) => {
      if (asking) return div().text_size(12).text_color(t.foreground).child(W.you);
      const unread = (this.members[n]?.last_read_seq ?? 0) < p.seq;
      return h_flex().gap(4).items_center().tooltip(unread ? W.unreadTip(n) : "")
        .child(div().text_size(12).text_color(unread ? t.foreground : t.dim).child(n === "all" ? W.everyone : n))
        .child(unread ? div().size(5).rounded_full().bg(t.accent) : div());
    });
    const face = answering ? div().size(14).flex_none().rounded_full().border(1.5).border_color(t.accent) : null; // 14 像素的乐器头像认不出是什么，不画；只有「你」的回答画一个空心圆
    const head = h_flex().h(20).gap(6).items_center()
      .child(face ?? div())
      .child(div().id(`pa-${p.seq}`).text_size(12).font_semibold().cursor_pointer().hover((s) => s.bg(t.hover)).rounded(3)
        .text_color(mine ? t.accent : scribe ? t.muted : t.foreground)
        .tooltip(scribe ? W.scribeTip : "")
        .on_click((e, cx) => { this.setFilter("member", p.agent); cx.notify(); }).child(answering ? W.you : p.agent))
      .child(answering && !targets.length ? div().text_size(11).text_color(t.dim).child("→") : div())
      .child(targets.length ? div().text_size(11).text_color(t.dim).child("→") : div())
      .children(targets)
      .child(info ? div().tooltip(tag ? `[${tag}]` : "").child(this.chip(t, info[0], this.tone(t, info[1]))) : div())
      .child(answering && p.via ? div().text_size(11).text_color(t.dim).child(W.viaNote(p.via)) : div())
      .child(p.task ? div().flex().id(`pt-${p.seq}`).h(16).px(5).rounded(4).items_center().text_size(10.5).text_color(t.muted).bg(t.hover)
        .cursor_pointer().on_click((e, cx) => { this.setFilter("task", p.task); cx.notify(); }).child(p.task) : div())
      .child(div().flex_1())
      .child(div().text_size(11).text_color(t.dim).flex_none().tooltip(String(p.time ?? "")).child(`#${p.seq}  ${relOrClock(p.time)}`));
    return v_flex().id(`p-${p.seq}`).gap(2).rounded(8).px(12).py(mine ? 8 : 4)
      .when(mine && !hit, (el) => el.bg(t.raised).border(1).border_color(t.border))
      .when(p.kind === "brief" && !hit, (el) => el.border_l(2).border_color(t.accent))
      .when(hit, (el) => el.bg(t.selected).border_l(3).border_color(t.accent))
      .child(head).child(this.bodyView(t, p, body))
      .child(asking && (p.options ?? []).length ? div().text_size(11.5).text_color(t.muted).child(W.options(p.options)) : div());
  }

  dateRow(t, text) {
    return h_flex().h(24).gap(10).items_center().text_size(11).text_color(t.dim)
      .child(div().flex_1().h(1).bg(t.border)).child(text).child(div().flex_1().h(1).bg(t.border));
  }

  // 空台插画加两句话（窗口很矮时不画插画）
  stageView(t, title, hint, small) {
    const tall = this.size.height >= 460;
    return v_flex().items_center().justify_center().gap(8).py(24)
      .child(tall ? svg(`${ASSETS}empty-stage.svg`).w(small ? 200 : 280).h(small ? 127 : 178).text_color(t.dim).opacity(small ? 0.7 : 1) : div())
      .child(div().text_size(13).font_medium().text_color(t.muted).child(title))
      .child(hint ? div().text_size(12).text_color(t.dim).child(hint) : div());
  }

  // 滚动以后，帖子流在底部、离底部不到一屏、超过一屏这三种位置变了，才重画一次（底部浮出的按钮跟着出现或消失）。
  // 滚轮事件里读到的还是上一帧的位置，所以等 120 毫秒、布局过了再读；同一时间只等一次。
  watchScroll(cx) {
    if (this.scrollWatch) return;
    this.scrollWatch = true;
    cx.spawn(async (cx) => {
      await cx.sleep(120);
      this.scrollWatch = false;
      if (scrollPlace(this.scroll) !== this.scrollPlace) cx.notify();
    });
  }

  referenceGroups() {
    const groups = new Map();
    const needs = this.onlyNeeds ? this.needSeqs() : null;
    for (const post of [...this.history.references].reverse()) {
      if (needs && !needs.has(post.seq)) continue;
      if (this.filter && !this.inScope(post, this.filter)) continue;
      if (!groups.has(post.task)) groups.set(post.task, new Map());
      const group = groups.get(post.task);
      for (const target of post.targets) if (!group.has(target)) group.set(target, post.seq);
    }
    return groups;
  }

  referencesView(t) {
    const groups = this.referenceGroups();
    const root = v_flex().flex_1().min_w(0).min_h(0).bg(t.background).px(12).gap(6);
    root.child(h_flex().h(36).flex_none().items_center().gap(8)
      .child(div().text_size(12).text_color(t.dim).child(W.refs))
      .child(this.historyButton(t, "exit-refs", W.back, () => { this.refLimit = 0; })));
    if (this.historyNotice()) root.child(div().text_size(11).text_color(t.ansi3).child(this.historyNotice()));
    const list = v_flex().id("delivered").flex_1().min_h(0).gap(6).overflow_y_scrollbar().track_scroll(this.refScroll);
    if (!groups.size) list.child(div().text_size(12).text_color(t.dim).child(W.noHits));
    let i = 0;
    outer: for (const [task, group] of groups) {
      if (i < this.refLimit) list.child(div().text_size(12).font_medium().child(task || W.noTask));
      for (const [target, seq] of group) {
        if (i++ === this.refLimit) {
          list.child(this.historyButton(t, "more-refs", W.moreRefs, () => { this.refLimit += FEED_PAGE; }));
          break outer;
        }
        const row = h_flex().gap(6).items_center().flex_none()
          .child(this.historyButton(t, "source-" + i, "#" + seq, cx => this.lookupPost(seq, cx)))
          .child(div().flex_1().min_w(0).text_size(12)
            .child(TextView.markdown("ref-" + i, "`" + target + "`").raw_html(false).selectable(true).scrollable(false)));
        if (/^https?:\/\//i.test(target)) row.child(this.historyButton(t, "url-" + i, W.visit, () => this.openUrl(target)));
        list.child(row);
      }
    }
    return root.child(list);
  }

  readMark() {
    const local = this.localMark?.id === this.history?.id ? this.localMark : null;
    try {
      const mark = JSON.parse(localStorage.getItem("caught:" + this.dir) ?? "null");
      if (mark?.id === this.history?.id && Number.isSafeInteger(mark?.seq) && Number.isFinite(mark.at) && (!local || mark.at >= local.at)) return mark;
    } catch { /* 存储不可用时仅保留当前窗口的进度 */ }
    return local;
  }

  markCaughtUp(history, seq) {
    if (this.history !== history || this.historyNotice() || this.readMark()?.seq > seq) return;
    this.localMark = { id: history.id, seq, at: Date.now() };
    try {
      localStorage.setItem("caught:" + this.dir, JSON.stringify(this.localMark));
      this.markFailed = false;
    } catch { this.markFailed = true; }
  }

  changesSinceMark() {
    if (this.historyNotice()) return null;
    const mark = this.readMark();
    const end = this.totalPosts();
    if (!mark || end <= mark.seq || Date.now() - mark.at < 300000 || this.dismissedThrough === end) return null;
    const counts = { done: 0, accept: 0, return: 0, scope: 0 };
    for (const [seq, kind] of this.history.changes) if (seq > mark.seq) counts[kind]++;
    return { ...counts, first: mark.seq + 1, end, questions: this.questionState().open.length };
  }

  changesView(t, changes) {
    return h_flex().flex_none().items_center().px(12).py(4).gap(6)
      .child(this.historyButton(t, "first-change", "#" + changes.first, cx => this.lookupPost(changes.first, cx)))
      .child(div().flex_1().min_w(0).text_size(11.5).text_color(t.dim).child(W.since(changes)))
      .child(this.historyButton(t, "dismiss-changes", W.dismissChanges, () => { this.dismissedThrough = changes.end; }));
  }

  closeLookup() {
    if (this.lookup) this.search.blur();
    this.lookup = null;
  }

  // 搜索只读开始时已经完整读到的页。新帖继续进动态，替换查询或换场后丢弃旧请求。
  async historyPage(page, id) {
    const r = await exec("sh", ["-c", READ_SH, "sh", this.dir + "/board.jsonl", id, String(page.start), String(page.bytes)]);
    const header = /^(\d+:\d+) (\d+) (\d+)\n/.exec(r.stdout);
    const text = header && r.stdout.slice(header[0].length);
    if (r.code !== 0 || header?.[1] !== id || Number(header[3]) !== page.start || utf8Len(text) !== page.bytes || !text.endsWith("\n"))
      throw new Error("board.jsonl");
    return text.split("\n").filter(line => line.trim()).map(line => JSON.parse(line));
  }

  lookupPost(seq, cx) {
    if (Number.isSafeInteger(seq) && seq > 0) this.findPosts("#" + seq, cx, seq);
  }

  findPosts(query, cx, target) {
    const h = this.history;
    const seq = target ?? (/^#\d+$/.test(query) ? Number(query.slice(1)) : null);
    const q = this.lookup = { query, end: this.totalPosts(), hits: [], count: 0, index: 0 };
    this.tab = "feed";
    if (this.search.value() !== query) this.search.set_value(query);
    this.search.focus();
    if (!query || !h) return;
    const pages = h.pages.map(page => ({ ...page }));
    const needs = this.onlyNeeds && !target ? this.needSeqs() : null;
    const filter = !target && this.filter;
    q.busy = true;
    cx.spawn(async cx => {
      try {
        for (const page of pages) {
          if (seq !== null && page.end < seq) continue;
          const posts = await this.historyPage(page, h.id);
          if (this.lookup !== q) return;
          for (const p of posts) {
            if (needs && !needs.has(p.seq)) continue;
            if (filter && !this.inScope(p, filter)) continue;
            const n = seq === null ? this.matches(p.text, query).length : Number(p.seq === seq);
            if (!n) continue;
            q.post ??= p;
            q.hits.push({ seq: p.seq, page, start: q.count });
            q.count += n;
          }
          if (seq !== null) break;
        }
      } catch { q.partial = true; }
      if (this.lookup !== q) return;
      q.busy = false;
      q.top = true;
      cx.notify();
    });
  }

  matches(text, query) {
    return Array.from(String(text ?? "").matchAll(new RegExp(query.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), "gi")), m => m.index);
  }

  moveHit(delta, cx) {
    const q = this.lookup;
    if (!q?.count || q.busy) return;
    const index = (q.index + delta + q.count) % q.count;
    const hit = q.hits.findLast(h => h.start <= index);
    q.busy = true;
    cx.spawn(async cx => {
      try {
        if (q.post.seq !== hit.seq) {
          const posts = await this.historyPage(hit.page, this.history.id);
          q.post = posts.find(p => p.seq === hit.seq);
        }
        q.index = index;
        q.start = hit.start;
        q.top = true;
      } catch { q.partial = true; }
      q.busy = false;
      if (this.lookup === q) cx.notify();
    });
  }

  historyButton(t, id, label, act) {
    return div().id(id).flex_none().px(4).text_size(12).text_color(t.accent).cursor_pointer()
      .on_click((_, cx) => { act(cx); cx.notify(); }).child(label);
  }

  lookupView(t) {
    const q = this.lookup;
    const root = v_flex().flex_1().min_w(0).min_h(0).bg(t.background).px(12).gap(6)
      .on_key_down((e, cx) => {
        if (e.key === "escape" && !this.typing) { this.closeLookup(); cx.stop_propagation(); cx.notify(); }
      });
    const bar = h_flex().h(36).flex_none().gap(6).items_center()
      .child(div().flex_1().min_w(0).h(26).px(6).border(1).border_color(t.border).rounded(5)
        .child(Input.new(this.search).h_full().text_size(12).text_color(t.foreground)))
      .child(this.historyButton(t, "submit-find", W.find, cx => this.findPosts(this.search.value(), cx)))
      .child(this.historyButton(t, "back", W.back, () => this.closeLookup()));
    root.child(bar);
    const row = h_flex().flex_none().gap(6).text_size(12).text_color(t.dim).items_center();
    row.child(q.busy ? W.loadingHistory : !q.query || q.editing ? W.findHint : !q.count ? W.noHits : (q.index + 1) + "/" + q.count);
    if (q.count > 1) for (const d of [-1, 1]) row.child(this.historyButton(t, "hit" + d, d < 0 ? W.prevHit : W.nextHit, cx => this.moveHit(d, cx)));
    if (q.end && q.end < this.totalPosts()) row.child(W.newPosts(this.totalPosts() - q.end));
    root.child(row);
    if (q.partial || this.historyNotice()) root.child(div().text_size(11).text_color(t.warn).child(this.historyNotice() || W.incomplete));
    const p = q.post;
    if (p) {
      root.child(div().text_size(12).text_color(t.dim).child(["#" + p.seq, p.agent, p.task, p.time].filter(Boolean).join(" · ")));
      if (!/^#\d+$/.test(q.query)) {
        const i = this.matches(p.text, q.query)[q.index - (q.start ?? 0)];
        root.child(div().text_size(12).bg(t.selected).px(6).py(4).child(p.text.slice(Math.max(0, i - 28), i) +
          "【" + p.text.slice(i, i + q.query.length) + "】" + p.text.slice(i + q.query.length, i + q.query.length + 40)));
      }
      if (q.top) { this.lookupScroll.scroll_to_item(0); q.top = false; }
      root.child(v_flex().id("history-post").flex_1().min_h(0).overflow_y_scrollbar().track_scroll(this.lookupScroll)
        .child(this.bodyView(t, p, p.text, true)));
    }
    return root;
  }


  feedView(t, narrow) {
    if (this.lookup) return this.lookupView(t);
    if (this.refLimit && this.history) return this.referencesView(t);
    const visible = this.visiblePosts();
    const label = !this.filter ? null : this.filter.kind === "member" ? W.onlyMember(this.filter.value) : W.onlyTask(this.filter.value);
    const toolbar = h_flex().h(36).px(16).gap(8).items_center().flex_none().border_b(1).border_color(t.border)
      .child(div().text_size(11.5).font_medium().text_color(t.dim).child(this.filter || this.onlyNeeds ? W.boardFiltered(visible.length, this.totalPosts()) : W.board))
      .child(this.onlyNeeds ? h_flex().id("clear-only").h(22).px(8).gap(6).items_center().rounded(5).bg(t.selected).text_size(11.5).cursor_pointer()
        .on_click((e, cx) => { this.onlyNeeds = false; this.toBottom = true; cx.notify(); })
        .child(W.onlyNeeds).child(div().text_color(t.muted).child("×")) : div())
      .child(label ? h_flex().id("clear-filter").h(22).px(8).gap(6).items_center().rounded(5).bg(t.selected).text_size(11.5).cursor_pointer()
        .on_click((e, cx) => { this.filter = null; this.toBottom = true; cx.notify(); })
        .child(label).child(div().text_color(t.muted).child("×")) : div());
    const task = this.filter?.kind === "task" && this.taskById(this.filter.value);
    const actions = this.filter || this.onlyNeeds ? h_flex().h(26).px(12).gap(6).items_center().flex_none() : toolbar;
    if (task?.brief_seq) actions.child(this.historyButton(t, "brief", W.briefLink, cx => this.lookupPost(task.brief_seq, cx)));
    if (task?.result_seq) actions.child(this.historyButton(t, "result", W.reportLink, cx => this.lookupPost(task.result_seq, cx)));
    actions.child(this.historyButton(t, "find", W.find, cx => this.findPosts("", cx)));
    if (this.history) actions.child(this.historyButton(t, "refs", W.refs, () => { this.refLimit = FEED_PAGE; this.refScroll.scroll_to_item(0); }));
    // 每个名字第一次出现（发帖或被点名）的序号：任务说明恰好是它第一次出现时，才画「入场」
    const first = this.derived().first;
    const rows = [];
    const index = {};
    let day = null;
    const hidden = Math.max(0, visible.length - this.feedLimit);
    if (hidden) {
      rows.push(h_flex().id("older").h(26).items_center().justify_center().text_size(11.5).text_color(t.accent).cursor_pointer().rounded(5)
        .hover((s) => s.bg(t.hover)).on_click((e, cx) => { this.feedLimit += FEED_PAGE; cx.notify(); })
        .child(W.older(hidden)));
    }
    const page = visible.slice(hidden);
    // 从提醒打开早期原帖时只补这一条，避免一次画几百条。
    if (hidden && visible[0] === this.selectedPost) page.unshift(this.selectedPost);
    page.forEach((p) => {
      const d = String(p.time ?? "").slice(0, 10);
      if (d !== day) { day = d; rows.push(this.dateRow(t, dayLabel(d))); }
      const entry = this.entryRow(t, p, first);
      if (entry) rows.push(entry);
      index[p.seq] = rows.length;
      rows.push(this.postView(t, p));
    });
    if (!visible.length) {
      rows.push(this.historyNotice() ? div().py(24).text_size(12).text_color(t.dim).child(this.historyNotice())
        : this.onlyNeeds ? div().py(24).text_size(12).text_color(t.dim).child(W.nothingForYou)
        : this.filter ? div().py(24).text_size(12).text_color(t.dim).child(W.noMatch)
        : this.stageView(t, W.stageTitle, W.stageHint, false));
    }
    if (this.meta?.ended) {
      rows.push(this.dateRow(t, W.fine));
      rows.push(this.stageView(t, "", W.endedNote, true));
    }
    const changes = this.changesSinceMark();
    if (!this.filter && !this.onlyNeeds && !this.historyNotice() && visible.length) {
      const history = this.history, end = this.totalPosts();
      rows.push(h_flex().justify_center().items_center().gap(6)
        .child(this.historyButton(t, "caught-up", W.mark + " #" + end, () => this.markCaughtUp(history, end)))
        .when(this.markFailed, el => el.child(div().text_size(11).text_color(t.dim).child(W.localOnly))));
    }
    const list = v_flex().id("ens-posts").flex_1().min_h(0).px(16).py(10).gap(10).items_center().overflow_y_scrollbar().mode("always").track_scroll(this.scroll)
      .on_scroll_wheel((_e, cx) => this.watchScroll(cx))
      .children(rows.map((r) => r.w_full().max_w(FEED_MAX)));
    const h = this.scroll;
    this.scrollPlace = scrollPlace(h);
    const atBottom = this.scrollPlace === "bottom";
    if (atBottom) this.newCount = 0;
    if (this.pendingJump != null) {
      const i = index[this.pendingJump];
      this.pendingJump = null;
      if (i != null) h.scroll_to_item(i);
    } else if (this.toBottom && rows.length) {
      h.scroll_to_item(rows.length - 1);
      this.toBottom = false;
    }
    // 不在底部时浮出的按钮：有新帖子时实心、写条数；没有新帖子但离底部超过一屏时淡一些，写「回到最新一条」（面板头不再放这个按钮）
    const fresh = this.newCount > 0 && !atBottom;
    const far = !fresh && this.scrollPlace === "far";
    const jump = fresh || far
      ? div().flex().id("new-posts").h(24).px(10).rounded_full().items_center().text_size(11.5).cursor_pointer()
          .when(fresh, (el) => el.bg(t.solid).text_color(t.solid_foreground))
          .when(far, (el) => el.bg(t.surface).border_1().border_color(t.border).text_color(t.muted).hover((s) => s.bg(t.hover).text_color(t.foreground)))
          .on_click((e, cx) => { this.toBottom = true; this.newCount = 0; cx.notify(); })
          .child(fresh ? W.newPosts(this.newCount) : W.latest)
      : null;
    // 在横排里 h_flex 默认垂直居中：不给 h_full，帖子流会按内容高度居中，上下都画出栏外（盖住标题栏）
    return v_flex().flex_1().min_w(0).min_h(0).bg(t.background).relative().overflow_hidden()
      .when(!narrow, (el) => el.h_full())
      .child(toolbar)
      .when(actions !== toolbar, el => el.child(actions))
      .when(Boolean(changes), el => el.child(this.changesView(t, changes)))
      .child(list)
      .child(jump ? h_flex().absolute().bottom(12).left(0).right(0).justify_center().child(jump) : div());
  }

  // 标题栏 ------------------------------------------------------------------

  scopeView(t) {
    const scope = this.meta?.scope;
    if (!scope) return div();
    const age = ago(scope.updated_at);
    const box = v_flex().flex_none().px(14).py(4).bg(t.chrome).border_b(1).border_color(t.border);
    // 指挥提的「不做的部分」在用户同意前不生效：标签写明待你确认哪个问题，用红色（还在等你）
    const proposed = scope.left_out_state === "proposed" && !this.meta?.ended;
    [scope.request, scope.done_when, scope.left_out].forEach((value, i) => {
      const omitted = i === 2 && !/^(nothing|none|无)[.。]?$/i.test(value.trim());
      const pending = i === 2 && proposed;
      const label = pending ? W.scopePending(scope.left_out_q) : W.scope[i];
      box.child(h_flex().id(`scope-${i}`).gap(8).items_center().text_size(12).tooltip(pending ? W.scopePendingTip(scope.left_out_q, value) : value)
        .child(div().flex_none().text_color(pending ? t.blocked : omitted ? t.ansi3 : t.muted).child(label))
        .child(div().flex_1().min_w(0).truncate().text_color(pending ? t.muted : omitted ? t.ansi3 : t.foreground).child(value.replace(/\s+/g, " ")))
        .children(i === 0 && age ? [
          div().id("scope-age").flex_none().text_size(11).text_color(t.dim).tooltip(scope.updated_at).child(W.scopeAge(age)),
        ] : []));
    });
    return box;
  }

  header(t, narrow, hasAttention) {
    const ended = Boolean(this.meta?.ended);
    const present = this.sortedMembers().filter((x) => x.name !== "conductor");
    const working = present.filter((x) => x.st === "working").length;
    const last = this.totalPosts();
    const mins = this.dataAt ? Math.max(1, Math.round((Date.now() - this.dataAt) / 60000)) : null;
    const stale = this.missing ? W.missing : this.error && mins ? W.staleRead(mins) : this.historyNotice();
    const right = narrow ? W.headRightNarrow(last)
      : ended ? W.headRightEnded(Object.keys(this.members).filter((n) => n !== "conductor").length, last)
      : W.headRight(present.length, working, last);
    return h_flex().h(44).px(14).gap(8).items_center().flex_none().bg(t.chrome).border_b(1).border_color(t.border)
      .child(svg(`${ASSETS}ensemble.svg`).size(16).flex_none().text_color(t.muted))
      .child(div().text_size(11.5).text_color(t.dim).flex_none().child(W.ensemble))
      .child(div().text_size(14).font_semibold().truncate().min_w(0).child(this.meta?.title ?? ""))
      .child(!narrow ? div().text_size(11).text_color(t.dim).flex_none().child(this.dir.split("/").pop()) : div())
      .child(ended ? this.chip(t, W.ended, t.dim) : div())
      .child(div().flex_1())
      .child(stale ? div().text_size(11).text_color(t.ansi3).truncate().min_w(0).tooltip(this.error ?? "").child(stale)
        : div().text_size(11).text_color(t.dim).flex_none().child(right))
      .children(hasAttention ? [] : [this.allButton(t)]);
  }

  conductorLossView(t) {
    if (!this.noConductor()) return null;
    const id = this.dir.split("/").pop();
    const present = Object.entries(this.members).filter(([n, m]) => n !== "conductor" && !m.dismissed).length;
    return v_flex().id("no-conductor").flex_none().px(14).py(8).gap(3).border_b(1).border_color(t.border)
      .child(div().font_semibold().text_color(t.ansi3).child(W.noConductor))
      .child(div().child(W.membersPresent(present)))
      .child(div().child(W.recoverConductor(this.meta.cwd)))
      .child(div().child(W.endWithoutConductor(id)));
  }

  // 整个 tab ------------------------------------------------------------------

  centered(t, root, title, hint, spin, stage) {
    return root.items_center().justify_center().gap(8).p(24)
      .child(spin ? svg("mods/workspace-chrome/spinner.svg").size(16).text_color(t.dim).spin(900) : div())
      .child(stage && this.size.height >= 460 ? svg(`${ASSETS}empty-stage.svg`).w(280).h(178).text_color(t.dim) : div())
      .child(div().text_size(title.length > 12 || stage ? 14 : 12).font_semibold().text_color(spin ? t.dim : t.foreground).child(title))
      .child(hint ? div().text_size(12).text_color(t.dim).child(hint) : div())
      .child(this.error ? div().text_size(11.5).text_color(t.blocked).child(W.readError(this.error)) : div());
  }

  // 第一次打开、还没有快照也还没读完时：画出框架（标题栏、各小节标题、看板的工具行），内容区留空，读完后内容直接出现
  frameView(t, root) {
    const id = this.dir.split("/").pop();
    return root
      .child(h_flex().h(44).px(14).gap(8).items_center().flex_none().bg(t.chrome).border_b(1).border_color(t.border)
        .child(svg(`${ASSETS}ensemble.svg`).size(16).flex_none().text_color(t.muted))
        .child(div().text_size(11.5).text_color(t.dim).flex_none().child(W.ensemble))
        .child(div().text_size(14).font_semibold().truncate().min_w(0).child(id))
        .child(div().text_size(11).text_color(t.dim).child(W.loadingHistory)))
      .child(h_flex().flex_1().min_h(0).overflow_hidden()
        .child(v_flex().w(SIDE).flex_none().h_full().p(10).gap(14).bg(t.chrome).border_r(1).border_color(t.border)
          .child(this.sectionTitle(t, W.tabMembers)).child(this.sectionTitle(t, W.tasks)))
        .child(v_flex().flex_1().min_w(0).h_full().bg(t.background)
          .child(h_flex().h(36).px(16).items_center().border_b(1).border_color(t.border)
            .child(div().text_size(11.5).font_medium().text_color(t.dim).child(W.board)))));
  }

  // 状态栏里的小入口：一行字，点它去这一场的看板 tab。当前 space 没有进行中的合奏时什么都不画。
  statusView(t, cx) {
    const dir = this.chooseDir();
    if (dir !== this.dir) { // 切了 space（或新开、结束了合奏）：换成那一场的数据
      this.resetFor(dir);
      cx.spawn(async (cx) => { await this.reload(); cx.notify(); });
    }
    if (!this.dir || !this.meta || this.meta.ended) return div().w(0).h(0);
    const present = this.sortedMembers().filter((x) => x.name !== "conductor");
    const blocked = present.filter((x) => x.st === "blocked").length;
    const working = present.filter((x) => x.st === "working").length;
    const noConductor = this.noConductor();
    const unread = noConductor ? 0 : this.unreadMentions("conductor");
    const id = this.dir.split("/").pop();
    const title = this.meta.title;
    const root = h_flex().id("ens-status").h(28).px(10).gap(8).items_center().flex_none().cursor_pointer()
      .text_size(12).hover((s) => s.bg(t.hover)).tooltip(W.statusTip)
      .on_click(() => this.openBoardTab(id, title));
    const asked = this.questionState().open.length;
    if (noConductor) {
      root.child(this.chip(t, W.noConductor, t.ansi3).h(18));
    } else if (asked || blocked) {
      root.child(this.chip(t, [asked ? W.statusQuestions(asked) : null, blocked ? W.statusApproval(blocked) : null].filter(Boolean).join(" · "), t.blocked).h(18).font_semibold());
    } else root.child(div().text_color(t.foreground).child(W.statusNormal(present.length, working)));
    if (this.historyNotice()) root.child(div().text_color(t.ansi3).child(this.historyNotice()));
    if (unread) root.child(this.chip(t, W.statusUnread(unread), t.accent).h(18));
    if (this.extra) root.child(div().text_size(10.5).text_color(t.dim).child(W.statusMore(this.extra)));
    return root;
  }

  tabsRow(t) {
    const pages = [["feed", `${W.tabBoard} ${this.visiblePosts().length}`], ["members", `${W.tabMembers} ${this.sortedMembers().length}`], ["tasks", `${W.tabTasks} ${this.liveTasks().length}`]];
    return h_flex().h(30).px(10).gap(4).items_center().flex_none().border_b(1).border_color(t.border).bg(t.chrome)
      .children(pages.map(([key, text]) => div().flex().id(`tab-${key}`).h(30).px(10).items_center().text_size(12).cursor_pointer()
        .hover((s) => s.bg(t.hover))
        .text_color(this.tab === key ? t.foreground : t.muted)
        .when(this.tab === key, (el) => el.font_semibold().border_b(2).border_color(t.accent))
        .on_click((e, cx) => { this.tab = key; if (key === "feed" && !this.lookup) this.toBottom = true; cx.notify(); }).child(text)));
  }

  render(cx) {
    this.frame = {}; // 这一帧里复用的实时数据，见 liveAgents
    try { return this.draw(cx); } finally { this.frame = null; }
  }

  draw(cx) {
    const t = theme();
    this.useLang();
    if (props()?.role === "status") return this.statusView(t, cx);
    this.assignVoices();
    const root = v_flex().id("ens-root").size_full().bg(t.chrome).text_color(t.foreground).text_size(12)
      .on_size_change((size, cx) => { this.size = size; cx.notify(); });
    if (this.overview) return this.overviewView(t, root, this.size.width < NARROW);
    if (!this.dir) return this.centered(t, root, W.noEnsembleTitle, W.noEnsembleHint, false, true);
    if (!this.meta && !this.loaded) return this.frameView(t, root);
    if (!this.meta) return this.centered(t, root, W.notFoundTitle, W.notFoundHint(this.dir.split("/").pop()));

    this.publishView(cx);
    const width = this.size.width;
    const narrow = width < NARROW;
    let body;
    if (!narrow) {
      const side = v_flex().id("ens-side").w(SIDE).flex_none().h_full().p(10).gap(14).bg(t.chrome).overflow_y_scrollbar().mode("always")
        .border_r(1).border_color(t.border).child(this.handView(t) ?? div()).child(this.tasksView(t, SIDE - 20)).child(this.rosterView(t, false)).child(this.taskListView(t, false) ?? div());
      body = h_flex().flex_1().min_h(0).overflow_hidden().child(side).child(this.feedView(t, false));
    } else {
      const page = this.tab === "members" ? v_flex().id("ens-page").flex_1().min_h(0).p(10).overflow_y_scrollbar().mode("always").child(this.handView(t) ?? div()).child(this.rosterView(t, true))
        : this.tab === "tasks" ? v_flex().id("ens-page").flex_1().min_h(0).p(10).overflow_y_scrollbar().mode("always").child(this.tasksView(t, Math.max(100, width - 20))).child(this.taskListView(t, true) ?? div())
        : this.feedView(t, true);
      body = v_flex().flex_1().min_h(0).child(this.tabsRow(t)).child(page);
    }
    const attention = this.attentionView(t, narrow);
    return root.child(this.header(t, narrow, !!attention)).child(this.conductorLossView(t) ?? div()).child(this.scopeView(t)).child(attention ?? div()).child(body);
  }
}
