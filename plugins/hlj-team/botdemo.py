"""A scripted day in the life of the team, written through the store's own functions.

The demo page shows what the panel looks like once the team has been running:
an item that went the whole way, one waiting for the owner's word on a push,
one with a bot's question open, one that failed, one at work. Everything is
written with the calls a live run makes, so the page reads it the same way.
Nothing in it is real: names, groups and findings are made up.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import botstore

STORE = "门店新系统-反馈群"
CLOUD = "新云犀-使用反馈群"
_fake_pids = iter(range(900001, 900100))


def _report(category: str, root_cause: str, location: str, evidence: list[str], confidence: float, gaps: list[str], summary: str) -> dict[str, Any]:
    return {"category": category, "root_cause": root_cause, "location": location, "evidence": evidence, "confidence": confidence, "gaps": gaps, "summary": summary}


ORDER_EMPTY = {
    "qwen": _report(
        "bugfix", "账号关联脱节：签约主体和买家不是同一个账号，订单挂在买家账号下", "user-order · CustomerOrderFacade.listByUserId",
        ["prod user-order 近 30 分钟：order/list 请求里 userId=102****31，响应 directOrders=[]",
         "hplus customer detail：customerAssociationStatus=UNLINKED",
         "代码：查不到关联时不查佣金订单（设计如此）"],
        0.72, ["没查到这个账号的历史关联记录"], "账号没关联上买家，所以订单列表是空的。",
    ),
    "ds": _report(
        "使用咨询", "提问者看的是客户档案页，不是订单页", "无代码位置",
        ["提问截图的标题栏是「客户详情」", "SLS 里近 30 分钟只有 customer/detail 请求，没有 order/list 请求"],
        0.55, ["没拿到提问者当时点的是哪个菜单"], "像是看错了页面，但把握不大。",
    ),
    "glm": _report(
        "bugfix", "订单接口按 userId 查，该客户的订单在另一个账号下", "user-order · CustomerOrderFacade.listByUserId",
        ["order/list 响应 directOrders=[]、commissionOrders=[]", "customerAssociationStatus=UNLINKED 时佣金直接不查"],
        0.68, ["数仓没同步到今天的订单"], "和 Qwen 指向同一处。",
    ),
}
BANK = {
    "qwen": _report(
        "使用咨询", "填写的支行名在联行号网点库里不存在：录入名和注册名不一致", "pay-center · BankBranchValidator",
        ["pay-center 日志：开户行不存在，请获取准确网点名称", "references/payment-branch-validation.md 的核对步骤"],
        0.88, [], "不是平台故障，改成注册的支行全称即可。",
    ),
    "ds": _report(
        "使用咨询", "同名支行属于另一家银行，网点库按联行号匹配不上", "pay-center · BankBranchValidator",
        ["错误文案在 BankBranchValidator 抛出", "当天没有发版和重启"],
        0.84, [], "让顾问按开户行的注册全称重填。",
    ),
    "glm": _report(
        "使用咨询", "支行名是俗称，网点库里只有注册全称", "pay-center · BankBranchValidator",
        ["日志里的网点名和网点库对不上", "当天时间线无异常"],
        0.86, [], "改填注册全称。",
    ),
}
NO_POP = {
    "qwen": _report(
        "bugfix", "推荐结果写了，但商家端的长连接当时不在线，消息落进了离线队列", "recommend · MerchantPushService.push",
        ["recommend 日志：push 返回 offline，已入队", "app-prod 共享库：该商家 14:02–14:19 无心跳"],
        0.61, ["没查到重新上线后有没有补推"], "消息发出去了，只是商家当时不在线。",
    ),
    "ds": _report(
        "bugfix", "商家端把「已推荐」类型的通知过滤掉了", "merchant · NotificationSettings",
        ["商家通知设置里 recommended=false（数仓截至昨天）", "今天是否改过设置查不到"],
        0.49, ["数仓没同步到今天的设置变更"], "可能是商家自己关了这类通知。",
    ),
    "glm": _report(
        "bugfix", "长连接离线导致消息入队，补推任务当天没有跑到这个商家", "recommend · OfflinePushJob",
        ["OfflinePushJob 当天 14:30 的批次日志里没有这个商家", "入队记录在 14:05"],
        0.58, ["批次为什么跳过它还没查清"], "补推没轮到。",
    ),
}


class _Clock:
    """The demo is written as if it happened over the last day: the store's clock is moved, then let run."""

    def __init__(self) -> None:
        self.offset = 0
        self._real = botstore.now

    def back(self, seconds: int) -> None:
        """Move the clock to this many seconds ago."""
        self.offset = seconds

    def pass_seconds(self, seconds: int) -> None:
        """Let time pass inside the story."""
        self.offset = max(0, self.offset - seconds)

    def __enter__(self) -> "_Clock":
        clock = self

        def now() -> str:
            return (datetime.now(timezone.utc) - timedelta(seconds=clock.offset)).isoformat(timespec="milliseconds")

        botstore.now = now  # type: ignore[assignment]
        return self

    def __exit__(self, *_: Any) -> None:
        botstore.now = self._real  # type: ignore[assignment]


CLOCK = _Clock()


def _turn(db: Path, chat_id: str, bot_id: str, role: str, number: int | None, steps: list[dict[str, Any]], words: str | None, *, how: str = "done", code: str | None = None, took: int = 0) -> dict[str, Any]:
    """One finished or running turn, with what it did and how long it took."""
    turn = botstore.create_turn(db, chat_id, bot_id, role, origin="flow", item_number=number)
    botstore.claim_turn(db, turn["id"], next(_fake_pids))
    for index, step in enumerate(steps):
        botstore.count_step(db, turn["id"])
        botstore.append(db, chat_id, "tool_call", None, step, turn["id"])
        if how == "running" and index == len(steps) - 1:
            return botstore.turn(db, turn["id"]) or turn
        CLOCK.pass_seconds(max(1, int(step.get("ms") or 0) // 1000 + 3))
    if took:
        CLOCK.pass_seconds(took)
    if words:
        botstore.append(db, chat_id, "message", "bot", {"text": words}, turn["id"])
    if how != "done":
        botstore.finish_turn(db, turn["id"], how, error_code=code, error_message="额度不足" if code == "MODEL_NO_QUOTA" else None)
    else:
        botstore.finish_turn(db, turn["id"], "done")
    return botstore.turn(db, turn["id"]) or turn


def _request(db: Path, bot_id: str, number: int, text: str, sender: str) -> str:
    chat = botstore.item_chat(db, bot_id, number)
    botstore.append(db, chat["id"], "message", "request", {"text": text, "from": sender, "item": number})
    return chat["id"]


def _locate(db: Path, number: int, bot_id: str, title: str, reports: dict[str, dict[str, Any]], question: str | None = None, running: bool = False, name: str = "") -> None:
    steps = [
        {"name": "sls_plan", "label": "确认服务名 · prod · user-order", "state": "completed", "ms": 812, "detail": "strategy=service-logstore，logstore=user-order"},
        {"name": "sls_logs", "label": "查发版时间线 · JVM running for", "state": "completed", "ms": 2140, "detail": "当天 10:12 user-order 全量重建一次，之后无重启"},
        {"name": "sls_logs", "label": "查线索 · 近 30 分钟 · userId", "state": "completed", "ms": 1903, "detail": "7 条，均为请求行"},
        {"name": "code_search", "label": "搜代码 · CustomerOrderFacade", "state": "completed", "ms": 240, "detail": "3 个文件命中"},
        {"name": "code_read", "label": "读代码 · CustomerOrderFacade.java 120-170", "state": "completed", "ms": 120, "detail": ""},
    ]
    chat_id = _request(db, bot_id, number, f"M4 派来一件事：{title}。查日志、查数仓、读代码，交一份你自己的报告。", "m4")
    botstore.add_event(db, number, "handoff", {"kind": "bot", "bot": "m4"}, {"to": bot_id})
    if question:
        botstore.set_link(db, number, bot_id, "locator", chat_id, "running")
        _turn(db, chat_id, bot_id, "locator", number, steps[:3], f"要下结论，先确认一点：{question}", took=4)
        ask = botstore.create_ask(db, number, bot_id, chat_id, question, ["线索列表", "客户档案"], 1)
        botstore.append(db, chat_id, "card", None, {"card": "ask", "ask": ask["id"]})
        return
    if running:
        botstore.set_link(db, number, bot_id, "locator", chat_id, "running")
        live = steps[:3] + [{"name": "sls_logs", "label": "查线索 · 换订单号再查", "state": "running"}]
        _turn(db, chat_id, bot_id, "locator", number, live, None, how="running")
        return
    botstore.set_link(db, number, bot_id, "locator", chat_id, "done", reports[bot_id])
    botstore.add_event(db, number, "report", {"kind": "bot", "bot": bot_id}, {"confidence": reports[bot_id]["confidence"]})
    found = reports[bot_id]
    _turn(
        db, chat_id, bot_id, "locator", number, steps,
        f"报告已交。\n\n**{found['summary']}**\n\n类别：{found['category']}；位置：{found['location']}；置信度 {found['confidence']:.2f}。"
        + (f"\n\n没查到的：{'；'.join(found['gaps'])}" if found["gaps"] else ""),
        took=6,
    )


def _judge(db: Path, number: int, title: str, verdict: dict[str, Any], drafts: dict[str, Any], *, how: str = "done", confirm: bool = False, sent: bool = False, code: str | None = None) -> None:
    chat = botstore.item_chat(db, "glm54", number, f"#{number} · {title}")
    botstore.append(db, chat["id"], "message", "request", {"text": f"三个定位员的报告到齐了：#{number} {title}。对照证据裁定，并写两段稿子。", "from": "flow", "item": number})
    for bot_id in _locators():
        botstore.add_event(db, number, "answer", {"kind": "bot", "bot": bot_id}, {"to": "glm54"})
    if how == "failed":
        botstore.set_link(db, number, "glm54", "judge", chat["id"], "failed", error_code=code)
        _turn(db, chat["id"], "glm54", "judge", number, [], None, how="failed", code=code, took=9)
        return
    steps = [{"name": "verdict", "label": "裁定 · 采信 " + "、".join(verdict["chosen"]), "state": "completed", "ms": 0, "detail": verdict["reasoning"]}]
    if drafts:
        steps.append({"name": "compose", "label": "写稿 · 反馈群摘要 + 研发群报告", "state": "completed", "ms": 0, "detail": "校验通过" if not drafts.get("errors") else "；".join(drafts["errors"])})
    botstore.set_link(db, number, "glm54", "judge", chat["id"], "running" if confirm else "done")
    botstore.add_event(db, number, "verdict", {"kind": "bot", "bot": "glm54"}, verdict)
    if confirm:
        _turn(db, chat["id"], "glm54", "judge", number, steps, "裁定好了，两段稿子也写好了。推不推到群里，等你一句话。", took=11)
        ask = botstore.create_ask(db, number, "glm54", chat["id"], "这两段稿子推到群里吗？", ["推送", "不推送"], 0, kind="push_confirm")
        botstore.append(db, chat["id"], "card", None, {"card": "ask", "ask": ask["id"]})
        return
    if sent:
        steps.append({"name": "push", "label": "推送 · 反馈群摘要、研发群报告", "state": "completed", "ms": 0, "detail": "两条都已送达"})
    _turn(db, chat["id"], "glm54", "judge", number, steps, verdict["summary"] + ("\n\n两段稿子已经推到群里。" if sent else ""), took=14)


def _locators() -> tuple[str, ...]:
    from bots import catalog

    return catalog.LOCATORS


def _scan(db: Path, labels: tuple[str, ...], *, live: bool = False) -> dict[str, Any]:
    """M4 at work in a group: a screenshot, a scroll, another screenshot."""
    chat = botstore.home_chat_id("m4")
    turn = botstore.create_turn(db, chat, "m4", "intake", origin="owner")
    botstore.claim_turn(db, turn["id"], next(_fake_pids))
    for index, label in enumerate(labels):
        if live and index == len(labels) - 1:
            botstore.count_step(db, turn["id"])
            botstore.append(db, chat, "tool_call", None, {"name": "computer_scroll", "label": label, "state": "running"}, turn["id"])
            return botstore.turn(db, turn["id"]) or turn
        botstore.count_step(db, turn["id"])
        botstore.append(db, chat, "tool_call", None, {"name": "computer_screenshot" if label.startswith("截图") else "computer_scroll", "label": label, "state": "completed", "ms": 640}, turn["id"])
        CLOCK.pass_seconds(4)
    return botstore.turn(db, turn["id"]) or turn


def _card(db: Path, chat: str, item: dict[str, Any]) -> None:
    botstore.append(db, chat, "card", None, {"card": "item", "item": item["number"], "title": item["title"], "status": item["status"]})


def write(db: Path) -> None:
    """Lay the scripted day into an empty store."""
    from bots import catalog

    botstore.ensure_home_chats(db, [bot["id"] for bot in catalog.BOTS])
    m4 = botstore.home_chat_id("m4")
    with CLOCK:
        # --- a day ago: the item that went all the way
        CLOCK.back(26 * 3600)
        botstore.append(db, m4, "message", "owner", {"text": "扫一下两个群"})
        first_scan = _scan(db, ("截图 · 门店新系统-反馈群", "往上滚一屏", "截图 · 点开图片", "关闭图片预览"))
        first = botstore.create_item(
            db, "m4", m4, "付款页提示开户行不存在", description="五月：付款平台报「开户行不存在，请获取准确网点名称」，填的是杭州某支行的俗称。",
            done_means="说清楚是录入问题还是平台故障，并给出怎么改",
            context={"group": STORE, "reporter": "五月", "happened_at": "昨天 15:10 左右", "seen": "付款页截图，错误提示在表单下方"},
        )
        n = first["number"]
        _card(db, m4, first)
        botstore.append(db, m4, "message", "bot", {"text": "门店新系统-反馈群：读到 2 条新消息，建了 1 件事，已派给 Qwen、DS、GLM。", "item": n}, first_scan["id"])
        botstore.finish_turn(db, first_scan["id"], "done")
        botstore.set_status(db, n, "working", {"kind": "flow"})
        for bot_id in catalog.LOCATORS:
            _locate(db, n, bot_id, first["title"], BANK)
        drafts = {
            "feedback": "五月，这个不是平台故障：填的支行名是俗称，网点库里只认注册全称。把开户行改成「XX银行杭州XX支行」的注册全称再提交就可以了。",
            "report": "## 结论\n使用咨询，不是故障。\n\n原因：开户行校验按联行号网点库匹配，录入名 ≠ 注册名。\n\n证据：pay-center 日志「开户行不存在」；当天无发版。\n\n建议：请顾问按注册全称重填。",
            "errors": [],
        }
        _judge(db, n, first["title"], {"decision": "adopt", "chosen": ["qwen", "glm"], "summary": "三份一致：是录入的支行名和注册全称对不上，不是平台故障。", "reasoning": "三份都引用了 pay-center 的同一条校验日志，且当天时间线无异常。", "confidence": 0.9}, drafts, sent=True)
        botstore.set_item(db, n, context={"drafts": drafts})
        for target, draft in (("feedback", "feedback"), ("deep", "report")):
            botstore.record_push(db, n, target, drafts[draft], "sent", {"ok": True})
            botstore.add_event(db, n, "push", {"kind": "bot", "bot": "glm54"}, {"target": target, "status": "sent"})
        botstore.set_status(db, n, "done", {"kind": "flow"}, "两段稿子已推送")
        botstore.mark_read(db, f"item-{n}-glm54")

        # --- an hour later: a duplicate the owner closed
        CLOCK.back(24 * 3600)
        dup = botstore.create_item(db, "m4", m4, "付款提示开户行不存在（又一次）", description="楼高：又是开户行那个报错。", context={"group": STORE, "reporter": "楼高", "happened_at": "昨天 16:40"})
        botstore.add_event(db, dup["number"], "commented", {"kind": "owner"}, {"text": f"和 #{n} 是同一个问题，等它的结论。"})
        botstore.set_status(db, dup["number"], "canceled", {"kind": "owner"}, "重复的反馈")

        # --- six hours ago: the judge could not afford to rule
        CLOCK.back(6 * 3600)
        stuck = botstore.create_item(db, "m4", m4, "佣金客户不显示", description="书瑶：客户档案里的佣金客户一栏是空的。", context={"group": CLOUD, "reporter": "书瑶", "happened_at": "10:05"})
        botstore.set_status(db, stuck["number"], "working", {"kind": "flow"})
        for bot_id in catalog.LOCATORS:
            _locate(db, stuck["number"], bot_id, stuck["title"], NO_POP)
        _judge(db, stuck["number"], stuck["title"], {}, {}, how="failed", code="MODEL_NO_QUOTA")
        botstore.set_status(db, stuck["number"], "needs_you", {"kind": "flow"})
        botstore.set_item(db, stuck["number"], wait_event="GLM 5.4 没能裁定：额度不足")

        # --- three hours ago: waiting for the owner's word on a push
        CLOCK.back(3 * 3600 + 600)
        botstore.append(db, m4, "message", "owner", {"text": "扫一下两个群"})
        scan = _scan(db, ("截图 · 新云犀-使用反馈群", "往上滚一屏", "截图 · 点开图片", "关闭图片预览", "往上滚一屏", "截图 · 新云犀-使用反馈群"))
        pop = botstore.create_item(
            db, "m4", m4, "已推荐商家群内不弹消息", description="书瑶：推荐了商家，群里没有弹消息。截图里推荐记录是有的。", done_means="查清消息是没发出去，还是发了没收到",
            context={"group": CLOUD, "reporter": "书瑶", "happened_at": "13:40 左右", "seen": "商家群会话截图，14:02 有一条「已推荐」记录，之后没有新消息"},
        )
        _card(db, m4, pop)
        botstore.append(db, m4, "message", "bot", {"text": "这一轮扫了两个群：\n\n- 新云犀-使用反馈群：读到 3 条新消息，新建 1 件事，已派给 Qwen、DS、GLM。\n- 门店新系统-反馈群：没有新消息。\n\n时间有一处看不清，记了「时间待核」。", "item": pop["number"]}, scan["id"])
        botstore.finish_turn(db, scan["id"], "done")
        botstore.set_status(db, pop["number"], "working", {"kind": "flow"})
        for bot_id in catalog.LOCATORS:
            _locate(db, pop["number"], bot_id, pop["title"], NO_POP)
        drafts = {
            "feedback": "书瑶，查到了：推荐是成功的，消息也发了，但商家那边当时不在线，所以群里没有弹。商家重新上线后应该会收到；如果到现在还没看到，把商家名发我，我去查补推。",
            "report": "## 结论\nbugfix：消息入队后没有补推。\n\n根因：商家端长连接 14:02–14:19 离线，OfflinePushJob 14:30 的批次没有跑到这个商家。\n\n证据：recommend 日志 push 返回 offline；app-prod 无心跳。\n\n建议：研发核对补推任务的筛选条件。",
            "errors": [],
        }
        _judge(db, pop["number"], pop["title"], {"decision": "synthesize", "chosen": ["qwen", "glm"], "summary": "采信 Qwen 和 GLM：消息发了但商家不在线，补推没轮到。DS 认为是商家关了通知，证据只有数仓截至昨天的设置，不足以推翻。", "reasoning": "两份都引用了同一时段的离线和批次日志；DS 的那条今天查不到。", "confidence": 0.66}, drafts, confirm=True)
        botstore.set_item(db, pop["number"], context={"drafts": drafts})
        for target, draft in (("feedback", "feedback"), ("deep", "report")):
            botstore.record_push(db, pop["number"], target, drafts[draft], "draft")
        botstore.set_status(db, pop["number"], "needs_you", {"kind": "bot", "bot": "glm54"})

        # --- a word in Qwen's own chat, answered
        CLOCK.back(150 * 60)
        qwen = botstore.home_chat_id("qwen")
        botstore.append(db, qwen, "message", "owner", {"text": "你能查什么？"})
        _turn(db, qwen, "qwen", "talk", None, [], "我能查 SLS 日志、数仓里的副本表和代码快照。把订单号、userId 或者报错里的词给我就行。", took=3)
        botstore.mark_read(db, qwen)

        # --- two hours ago: a locator needs one detail
        CLOCK.back(125 * 60)
        botstore.append(db, m4, "message", "owner", {"text": "门店群再看一眼"})
        scan = _scan(db, ("截图 · 门店新系统-反馈群", "往上滚一屏"))
        empty = botstore.create_item(db, "m4", m4, "订单 tab 显示为空", description="楼高：这个客户档案里订单 tab 是空的，客户说昨天下过单。", done_means="说清楚订单为什么没显示", context={"group": STORE, "reporter": "楼高", "happened_at": "11:20 左右"})
        _card(db, m4, empty)
        botstore.append(db, m4, "message", "bot", {"text": f"读到 1 条新消息，建了 1 件事，已派给 Qwen、DS、GLM。", "item": empty["number"]}, scan["id"])
        botstore.finish_turn(db, scan["id"], "done")
        botstore.set_status(db, empty["number"], "working", {"kind": "flow"})
        _locate(db, empty["number"], "qwen", empty["title"], ORDER_EMPTY)
        _locate(db, empty["number"], "glm", empty["title"], ORDER_EMPTY)
        _locate(db, empty["number"], "ds", empty["title"], ORDER_EMPTY, question="客户说昨天下的单，是在这个账号下的，还是另一个账号？")
        botstore.set_status(db, empty["number"], "needs_you", {"kind": "bot", "bot": "ds"})

        # --- forty minutes ago: at work now
        CLOCK.back(2400)
        botstore.append(db, m4, "message", "owner", {"text": "再扫一遍"})
        scan = _scan(db, ("截图 · 门店新系统-反馈群", "往上滚一屏", "截图 · 门店新系统-反馈群"))
        fresh = botstore.create_item(db, "m4", m4, "客户档案里搜不到刚建的客户", description="书瑶：刚在 CRM 里建的客户，档案页搜名字搜不到。", context={"group": STORE, "reporter": "书瑶", "happened_at": "刚才"})
        _card(db, m4, fresh)
        botstore.append(db, m4, "message", "bot", {"text": "门店新系统-反馈群：有 1 条新消息，建了 1 件事，已派给 Qwen、DS、GLM。继续往上扫。", "item": fresh["number"]}, scan["id"])
        botstore.set_status(db, fresh["number"], "working", {"kind": "flow"})
        _locate(db, fresh["number"], "qwen", fresh["title"], ORDER_EMPTY)
        _locate(db, fresh["number"], "ds", fresh["title"], ORDER_EMPTY, running=True)
        _locate(db, fresh["number"], "glm", fresh["title"], ORDER_EMPTY, running=True)
        botstore.finish_turn(db, scan["id"], "done")
        _scan(db, ("截图 · 门店新系统-反馈群", "往上滚一屏"), live=True)
    botstore.put_automation(db, "scan", "m4", "扫群", 120, "09:00", "21:00", "扫一下两个群", enabled=False)
    botstore.set_automation(db, "scan", last_run_at=(datetime.now(timezone.utc) - timedelta(minutes=40)).isoformat(timespec="milliseconds"), last_result="读到 4 条，新建 2 件事")
