"""回归：询卖问句是在求购，不是出售帖，不能触发关键词推送。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import monitor  # noqa: E402


class BuyInquiryTest(unittest.TestCase):
    def test_mixed_collect_and_sell_request_is_buying(self):
        title = "[收]+600收dartnode i7 独服哈，配置升级马上锁定了，赶紧出哈"
        self.assertTrue(monitor.is_buy_inquiry(title))
        self.assertFalse(monitor.has_trade_intent(title))
        self.assertFalse(monitor.section_allows("trade", {"trade"}, title, False))

    def test_question_form_buy_requests(self):
        for title in (
            "有出绿云vds的吗",
            "有出green cloud  黑五 LA  美西地区的  大JJ  4C12G吗？",
            "taxi 有人出5刀/月这款吗",
            "绿云东京 EPYCJP-2 35刀那款有人出么",
            "有老哥要出 minimax 的老套餐吗？",
            "有没有人出绿云 JP 2222 IIJ 内存流量翻倍款 三年付",
            "有没有大佬出我一个绿云 JP 2222 IIJ 内存流量翻倍款 三年付的版本啊，跪求一个",
            "有没有出绿云 12.12 sjc的",
            "现在还有卖阿里云上海季抛的那个吗？",
            "收个MegaBox原邮，MALIBU加700块换个，有出的联系",
            "溢价收CC 1C2G60G 15刀/年的这款 有出的老哥请私信",
            "求推荐西欧独服 ovh之类的 有出的也可以报价",
            "有出的吗？",
            "绿云vds出吗？",
            "哪位大佬出绿云vds",
            "【收】有没有出seednet的家宽机的，感觉很小众。",
            "有没有卖阿里云日本cdt的已经开好了的。",
            "有出Apple美区礼品卡的大佬么",
            "没人出大盘鸡吗",
            "联通有什么快乐鸡啊    cdt、aws不要推荐，我嫌麻烦，推荐一下美西/亚太，吃灰的可以出给我",
            "担心DMIT 瓦工放货掉价的可以出给我，持币溢价收MALIBU，MEGABOX，瓦工阿姆斯特丹",
            "[收机]10r 收v6vps v6 0.6刀月付 账单 不想续费的可以出给我",
            "shandun de 9929，有大佬摸完不用的，出给我摸摸",
            "DMIT的LAX.AS3.Pro.Pocket有人要放生的吗？可否转给我呢😄",
            "有大佬出我一台绿云vds吗",
            "[WTB] Greencloud VPS in Hanoi-Vietnam Location",
            "WTB: Akile HKLite 1C1G",
            "Want to buy Greencloud VPS in Hanoi",
            "Looking to buy Akile HKLite One",
        ):
            with self.subTest(title=title):
                self.assertTrue(monitor.is_buy_inquiry(title))
                self.assertFalse(monitor.has_trade_intent(title))

    def test_sale_titles_are_not_buy_inquiries(self):
        for title in (
            "出绿云东京 4C4G",
            "【出】绿云vds 1C 100元",
            "出绿云vds 100元，有人要吗？",
            "出绿云vds，有收的吗",
            "绿云vds 100元出",
            "70出 TAXI 洛杉矶 IPv6 Only 6刀年付",
            "出 绿云vds，带价来",
            "绿云vds 出售，需要的联系",
            "绿云vds 溢价转让",
            "已出绿云vds",
            "溢价400出绿云",
            "绿云东京 EPYCJP-2 35刀那款出",
            "已经买了，刚收的绿云vds，还没出问题",
            "还有两台，出完即止",
            "【出】DMIT LAX.AS3.Pro.TINY 年付，剩余 368 天，明盘 950（还没出）",
            "出我自用的绿云vps，100元",
            "出我闲置的绿云vps，需要的联系",
        ):
            with self.subTest(title=title):
                self.assertFalse(monitor.is_buy_inquiry(title))

    def test_sale_titles_keep_trade_intent(self):
        for title in (
            "出绿云东京 4C4G",
            "【出】绿云vds 1C 100元",
            "出绿云vds 100元，有人要吗？",
            "出绿云vds，有收的吗",
            "绿云vds 出售，需要的联系",
            "绿云vds 溢价转让",
        ):
            with self.subTest(title=title):
                self.assertTrue(monitor.has_trade_intent(title))
                self.assertTrue(monitor.section_allows("trade", {"trade"}, title, False))

    def test_buy_inquiry_rejected_in_every_section(self):
        for cat in ("trade", "daily", "review"):
            with self.subTest(category=cat):
                self.assertFalse(monitor.section_allows(cat, {"trade"}, "有出绿云vds的吗", False))
                self.assertFalse(monitor.section_allows(cat, None, "有出绿云vds的吗", True))
        # LowEndTalk 的 Service Transfers 映射到 trade，英文 WTB 也要拦。
        self.assertFalse(monitor.section_allows(
            "Service Transfers", {"trade"}, "[WTB] Greencloud VPS in Hanoi-Vietnam Location", False
        ))

    def test_seller_asking_for_buyers_is_still_a_sale(self):
        # 卖家反问“有人要吗/有收的吗”是在找买家，不是求购问句。
        for title in (
            "出绿云vds，有人要吗？",
            "绿云vds 有收的吗？",
            "出绿云vds，要的私",
            "出绿云vds，有收的吗",
        ):
            with self.subTest(title=title):
                self.assertFalse(monitor.is_buy_inquiry(title))
                self.assertTrue(monitor.section_allows("trade", {"trade"}, title, False))
        for title in ("出绿云vds，有人要吗？", "出绿云vds，有收的吗", "出绿云vds，要的私"):
            with self.subTest(title=title):
                self.assertTrue(monitor.has_trade_intent(title))
                self.assertTrue(monitor.section_allows("review", {"trade"}, title, False))

    def test_non_trade_words_are_not_buy_inquiries(self):
        for title in (
            "有没有出过这个问题？",
            "你们有没有出现问题？",
            "有没有出路？",
            "有没有什么办法？",
            "绿云vds 怎么还没有出账单？",
            "还没有出结果吗？",
        ):
            with self.subTest(title=title):
                self.assertFalse(monitor.is_buy_inquiry(title))


if __name__ == "__main__":
    unittest.main()
