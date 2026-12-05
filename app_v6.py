"""
구독 다이어트 에이전트 '알뜰냥' (Subscription Diet Agent) — 공모전 출품작
=======================================================================
여러 구독(OTT·음악·AI·배달·멤버십 등)이 쌓여 매달 새는 돈을 줄여 주는 AI 에이전트 웹앱입니다.

■ 핵심 구조
  1) 규칙 기반 에이전트  SubscriptionDietAgent
       인지(perceive) → 분석(analyze) → 중복 탐지(find_overlaps) → 판단(decide) → 계획(make_plan)
       1회 사용당 비용과 같은 분야 중복을 계산해 유지·다운그레이드·해지를 추천하고,
       fit_budget()으로 월 예산·목표 개수에 맞는 '끊을 구독 조합'을 찾습니다.
  2) 생성형 AI  Google Gemini (google-genai SDK)
       ai_read_subscriptions() : 결제 문자·구독 화면 캡처(이미지)를 읽어 구독 목록(JSON)으로 변환 — 멀티모달
       ai_cat_advice()         : 내 구독 정보와 에이전트 판단을 근거로 알뜰냥 말투 맞춤 상담
       · 붐비는 모델은 자동으로 다음 모델로 대체(_generate), 1인·앱 전체 하루 사용 한도로 무료 한도 보호
  3) 화면  Streamlit (PC·모바일 겸용)
       홈(캐릭터·요약·AI 상담) / 구독(등록·AI 자동 등록·해지 추천) / 가계부(월별 기록·지난달 보기) /
       알림(결제 달력·캘린더 알림) / 설정(효과음·알림)
  4) 저장  사용자 브라우저 localStorage (서버에 개인 기록을 남기지 않음)

■ 실행 방법
  pip install -r requirements.txt
  .streamlit/secrets.toml 에 GEMINI_API_KEY 를 넣고 (없으면 AI 기능만 '준비 중'으로 표시)
  streamlit run app_v6.py

■ 개발 도구: Python 3.12, Streamlit, Google Gemini API, Claude Code(AI 코딩 보조), GitHub, Streamlit Cloud
"""

import calendar
import html
import re
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote

KST = timezone(timedelta(hours=9))


def kst_today():
    """서버가 어디에 있든 한국 날짜 기준으로 계산해요"""
    return datetime.now(KST).date()

# ─────────────────────────────────────────────
# 1. 서비스 정보
#    link: 공식 해지 안내 페이지 / how: 앱 안에서 해지하는 경로
#    (2026-12-01 검색으로 확인한 정보만 넣었고, 나머지는 검색 링크로 대신합니다.
#     서비스 화면은 업데이트로 바뀔 수 있습니다.)
# ─────────────────────────────────────────────
CATEGORIES = {
    "🎬 OTT": ["넷플릭스", "티빙", "웨이브", "쿠팡플레이", "디즈니+", "왓챠"],
    "🤖 AI·LLM": ["ChatGPT", "Claude", "Gemini", "Perplexity", "Midjourney"],
    "🛵 배달": ["배민클럽", "요기패스X"],
    "🛍️ 멤버십": ["네이버플러스 멤버십", "쿠팡 와우", "컬리멤버스"],
    "🎵 음악": ["유튜브 프리미엄", "멜론", "지니", "스포티파이", "바이브"],
    "☁️ 클라우드·기타": ["iCloud+", "Google One", "밀리의서재"],
}
CUSTOM_CATEGORY = "➕ 직접 추가"
NO_OVERLAP_CATEGORIES = {"☁️ 클라우드·기타", CUSTOM_CATEGORY}

# price: 요금제·가격을 확인하는 공식 페이지
# cancel: [해지하기] 버튼이 연결되는 곳 / direct=True 이면 로그인 후 바로 해지·구독관리 화면
# how: 해지 경로 (공식 화면 기준, 2026-12-01 확인)
SERVICE_INFO = {
    # OTT
    "넷플릭스": {"price": "https://help.netflix.com/ko/node/24926", "cancel": "https://www.netflix.com/cancelplan", "direct": True,
              "how": "멤버십 관리 → 해지 → 해지 완료"},
    "티빙": {"price": "https://www.tving.com", "cancel": "https://www.tving.com", "direct": False,
           "how": "프로필 → 고객센터 → 다음 회차 결제 해지"},
    "웨이브": {"price": "https://www.wavve.com", "cancel": "https://www.wavve.com", "direct": False,
            "how": "MY → 이용권 → 이용권 내역에서 해지"},
    "쿠팡플레이": {"price": "https://www.coupang.com", "cancel": "https://www.coupang.com", "direct": False,
              "how": "와우 멤버십 혜택이라 와우를 해지해야 해요: 마이쿠팡 → 설정 → 와우 멤버십 → 해지하기"},
    "디즈니+": {"price": "https://www.disneyplus.com/ko-kr", "cancel": "https://www.disneyplus.com/ko-kr", "direct": False, "how": ""},
    "왓챠": {"price": "https://watcha.com", "cancel": "https://watcha.com", "direct": False,
           "how": "프로필 → 설정 → 하단 '해지 신청' (앱: 마이페이지 → 설정 → 계정 설정 → 해지하기)"},
    # AI·LLM
    "ChatGPT": {"price": "https://chatgpt.com/ko-KR/pricing/", "cancel": "https://help.openai.com/ko-kr/articles/7232927", "direct": False,
                "how": "가입한 곳(웹·앱스토어·구글플레이)에서 취소"},
    "Claude": {"price": "https://claude.com/ko/pricing", "cancel": "https://claude.ai/settings/billing", "direct": True,
               "how": "설정 → 청구 → 취소"},
    "Gemini": {"price": "https://one.google.com/about/plans?hl=ko", "cancel": "https://support.google.com/googleone/?hl=ko", "direct": False,
               "how": "Google One 멤버십 취소하기 안내 참고"},
    "Perplexity": {"price": "https://www.perplexity.ai", "cancel": "https://www.perplexity.ai", "direct": False,
                   "how": "계정의 구독·청구 설정에서 자동 갱신 해제"},
    "Midjourney": {"price": "https://docs.midjourney.com/hc/en-us/articles/27870484040333-Comparing-Midjourney-Plans",
                   "cancel": "https://www.midjourney.com/account/", "direct": True, "how": "Manage Subscription → Cancel Plan"},
    # 배달
    "배민클럽": {"price": "https://www.baemin.com", "cancel": "https://www.baemin.com", "direct": False,
             "how": "앱: 마이배민 → 배민클럽 → 해지하기 → 배민클럽 해지하기"},
    "요기패스X": {"price": "https://www.yogiyo.co.kr", "cancel": "https://www.yogiyo.co.kr", "direct": False,
              "how": "앱: 마이요기요 → 요기패스X 관리에서 해지"},
    # 멤버십
    "네이버플러스 멤버십": {"price": "https://www.naver.com", "cancel": "https://www.naver.com", "direct": False,
                   "how": "MY 멤버십 → 설정 → 네이버플러스 멤버십 관리 → 멤버십 해지하기"},
    "쿠팡 와우": {"price": "https://www.coupang.com", "cancel": "https://www.coupang.com", "direct": False,
              "how": "마이쿠팡 → 설정 → 와우 멤버십 → 해지하기 → 해지 신청 완료하기"},
    "컬리멤버스": {"price": "https://www.kurly.com", "cancel": "https://www.kurly.com", "direct": False, "how": ""},
    # 음악
    "유튜브 프리미엄": {"price": "https://www.youtube.com/premium", "cancel": "https://www.youtube.com/paid_memberships", "direct": True,
                 "how": "유료 멤버십 → 멤버십 관리 → 해지"},
    "멜론": {"price": "https://www.melon.com", "cancel": "https://www.melon.com", "direct": False,
           "how": "내정보 → 이용권/쿠폰/캐시 → 변경/해지"},
    "지니": {"price": "https://www.genie.co.kr", "cancel": "https://www.genie.co.kr", "direct": False, "how": ""},
    "스포티파이": {"price": "https://www.spotify.com/kr-ko/premium/", "cancel": "https://support.spotify.com/kr-ko/", "direct": False,
              "how": "계정 페이지 → 구독 관리 → Premium 해지"},
    "바이브": {"price": "https://vibe.naver.com", "cancel": "https://vibe.naver.com", "direct": False, "how": ""},
    # 클라우드·기타
    "iCloud+": {"price": "https://www.apple.com/kr/icloud/", "cancel": "https://support.apple.com/ko-kr/118428", "direct": False,
                "how": "아이폰 설정 → 사용자 이름 → 구독"},
    "Google One": {"price": "https://one.google.com/about/plans?hl=ko", "cancel": "https://support.google.com/googleone/?hl=ko", "direct": False,
                   "how": "Google One 멤버십 취소하기 안내 참고"},
    "밀리의서재": {"price": "https://www.millie.co.kr", "cancel": "https://www.millie.co.kr", "direct": False,
              "how": "관리 → 나의 정기구독 → 나의 정기구독 관리 → 자동 결제 해지 신청"},
}
APP_STORE_TIP = "앱스토어·구글플레이로 결제했다면 그 스토어의 '구독' 메뉴에서 해지해야 해요."

# ─────────────────────────────────────────────
# 1-1. 요금제별 참고 가격 (월, 원) — 2026-12 기준 공개 자료로 정리
#   ★ 표시가 등록할 때 기본으로 들어가는 요금제(보통 스탠다드)
#   달러 결제 서비스는 1달러≈1,450원으로 어림했어요. 실제 청구액은 환율·세금에 따라 달라요.
#   가격은 바뀔 수 있으니 '💰 공식 가격 보기'로 확인하고 다르면 직접 고치면 돼요.
# ─────────────────────────────────────────────
PRICE_AS_OF = "2026년 12월"
PLANS = {
    # OTT
    "넷플릭스": [("광고형 스탠다드", 7000), ("★스탠다드", 13500), ("프리미엄", 17000)],
    "티빙": [("광고형 스탠다드", 5500), ("베이직", 9500), ("★스탠다드", 13500), ("프리미엄", 17000)],
    "웨이브": [("광고형", 5500), ("베이직", 7900), ("★스탠다드", 10900), ("프리미엄", 13900)],
    "쿠팡플레이": [("★와우 회원 포함", 0)],
    "디즈니+": [("★스탠다드", 9900), ("프리미엄", 13900)],
    "왓챠": [("★베이직", 7900), ("프리미엄", 12900)],
    # AI·LLM
    "ChatGPT": [("Go", 13000), ("★Plus", 29000), ("Pro", 290000)],
    "Claude": [("★Pro", 29000), ("Max 5x", 145000), ("Max 20x", 290000)],
    "Gemini": [("Google AI Plus", 11000), ("★Google AI Pro", 29000)],
    "Perplexity": [("★Pro", 29000)],
    "Midjourney": [("★Basic", 14500), ("Standard", 43500), ("Pro", 87000)],
    # 배달
    "배민클럽": [("★배민클럽", 3990)],
    "요기패스X": [("★요기패스X", 2900)],
    # 멤버십
    "네이버플러스 멤버십": [("★월간", 4900)],
    "쿠팡 와우": [("★와우 멤버십", 7890)],
    "컬리멤버스": [("★컬리멤버스", 1900)],
    # 음악
    "유튜브 프리미엄": [("라이트", 8500), ("뮤직 프리미엄", 11990), ("★프리미엄", 14900)],
    "멜론": [("★스트리밍클럽", 10900), ("Hi-Fi 스트리밍클럽", 13200)],
    "지니": [("★무제한 듣기", 9240)],
    "스포티파이": [("★프리미엄 개인", 11990)],
    "바이브": [("★무제한 듣기 (12/31 종료 예정)", 8500)],
    # 클라우드·기타
    "iCloud+": [("50GB", 1100), ("★200GB", 4400), ("2TB", 14000)],
    "Google One": [("★100GB", 2400), ("2TB (AI Plus 포함)", 11900)],
    "밀리의서재": [("★월 정기구독", 9900)],
}
CUSTOM_PLAN = "✍️ 직접 입력"


def plan_names(name):
    """서비스의 요금제 이름 목록 (★ 기본 요금제 표시 포함)"""
    return [p.lstrip("★") for p, _ in PLANS.get(name, [])]


def default_plan(name):
    """등록할 때 자동으로 들어갈 (요금제, 가격). 정보가 없으면 (직접 입력, 0)"""
    plans = PLANS.get(name)
    if not plans:
        return CUSTOM_PLAN, 0
    p, price = next(((p, v) for p, v in plans if p.startswith("★")), plans[0])
    return p.lstrip("★"), price


def plan_price(name, plan):
    """서비스·요금제 이름으로 월 참고 가격(원)을 찾아요 (없으면 None)"""
    return next((v for p, v in PLANS.get(name, []) if p.lstrip("★") == plan), None)


def search_link(name, what="구독 해지 방법"):
    """공식 해지 링크가 없을 때 쓰는 '○○ 해지 방법' 검색 링크"""
    return "https://www.google.com/search?q=" + quote(f"{name} {what}")


def default_link(name):
    """[해지하기] 버튼 링크"""
    return SERVICE_INFO.get(name, {}).get("cancel") or search_link(name)


def price_link(name):
    """가격 확인 링크"""
    return SERVICE_INFO.get(name, {}).get("price") or search_link(name, "요금제 가격")


def cancel_label(name, link):
    """버튼 문구: 해지 화면 바로가기 / 홈페이지 / 검색"""
    if "google.com/search" in link:
        return "해지 방법 찾기", "search"
    info = SERVICE_INFO.get(name, {})
    if link == info.get("cancel") and not info.get("direct"):
        return "홈페이지에서 해지", "home"
    return "해지하기", "direct"


# 한 달 사용 빈도 → 월 사용 횟수(어림값)
FREQ = {"거의 안 씀": 0, "월 1~2회": 2, "주 1회": 4, "주 2~3회": 10, "거의 매일": 25}
FREQ_LABELS = list(FREQ)

# 시연용 예시 데이터 (금액은 모두 가상의 예시 금액입니다)
SAMPLE_DATA = [
    ("넷플릭스", "🎬 OTT", 13000, "주 2~3회", 15),
    ("티빙", "🎬 OTT", 10000, "월 1~2회", 3),
    ("쿠팡플레이", "🎬 OTT", 0, "월 1~2회", 20),
    ("ChatGPT", "🤖 AI·LLM", 29000, "거의 매일", 10),
    ("Claude", "🤖 AI·LLM", 29000, "거의 매일", 5),
    ("Gemini", "🤖 AI·LLM", 29000, "월 1~2회", 22),
    ("배민클럽", "🛵 배달", 3000, "주 1회", 8),
    ("요기패스X", "🛵 배달", 5000, "월 1~2회", 18),
    ("쿠팡 와우", "🛍️ 멤버십", 8000, "주 2~3회", 1),
    ("유튜브 프리미엄", "🎵 음악", 15000, "거의 매일", 12),
    ("밀리의서재", "☁️ 클라우드·기타", 10000, "거의 안 씀", 25),
]

KEEP, DOWNGRADE, CANCEL, CHECK = "🟢 유지", "🟡 다운그레이드", "🔴 해지", "⚪ 확인 필요"


# ─────────────────────────────────────────────
# 2. 에이전트 (UI와 분리된 순수 로직)
# ─────────────────────────────────────────────
@dataclass
class Subscription:
    """구독 하나의 정보 (이름·분류·월 요금·사용 빈도·결제일·해지 링크)"""
    name: str
    category: str
    price: int        # 월 요금(원)
    freq: str         # 한 달 사용 빈도
    pay_day: int      # 매월 결제일(1~31)
    link: str = ""    # 해지 안내 링크

    @property
    def uses(self):
        """사용 빈도 글자('주 1회' 등)를 한 달 사용 횟수(숫자)로"""
        return FREQ.get(self.freq, 0)

    @property
    def cost_per_use(self):
        """1회 사용당 비용 = 월 요금 ÷ 한 달 사용 횟수"""
        return None if self.uses == 0 else self.price / self.uses


@dataclass
class Decision:
    """에이전트가 구독 하나에 내린 판정과 그 이유"""
    sub: Subscription
    verdict: str
    reason: str
    short: str = ""   # 카드에 보여 줄 짧은 이유


@dataclass
class AgentResult:
    """에이전트 한 번 실행 결과 (합계·판정 목록·중복·계획·생각 과정 로그)"""
    logs: list = field(default_factory=list)
    decisions: list = field(default_factory=list)
    monthly_total: int = 0
    yearly_total: int = 0
    yearly_saving: int = 0
    upcoming: list = field(default_factory=list)   # [(Decision, 다음 결제일, 남은 일수)]


class SubscriptionDietAgent:
    """목표: 사용자의 구독료를 줄이는 계획 세우기.
    도구(tool) 역할을 하는 메서드를 단계별로 호출하며 스스로 판단합니다."""

    def __init__(self, low_use=1, cancel_cpu=3000, downgrade_cpu=1000, today=None):
        """판단 기준: 저사용 기준 횟수, 해지·다운그레이드를 권할 1회 사용당 비용(원)"""
        self.low_use = low_use
        self.cancel_cpu = cancel_cpu
        self.downgrade_cpu = downgrade_cpu
        self.today = today or kst_today()

    # 도구 1: 파악
    def perceive(self, subs):
        """① 인지: 구독 목록을 받아 월 합계를 계산하고 생각 과정을 기록"""
        total = sum(s.price for s in subs)
        cats = {}
        for s in subs:
            cats[s.category] = cats.get(s.category, 0) + 1
        msgs = [f"구독 {len(subs)}개, 월 합계 {total:,}원을 확인했습니다."]
        msgs += [f"{c}: {n}개" for c, n in cats.items()]
        missing = [s.name for s in subs if s.price == 0]
        if missing:
            msgs.append(f"요금이 0원인 서비스(다른 멤버십에 포함 등): {', '.join(missing)}")
        return total, msgs

    # 도구 2: 분석
    def analyze(self, subs):
        """② 분석: 구독마다 1회 사용당 비용을 계산"""
        msgs = []
        for s in sorted(subs, key=lambda x: -(x.cost_per_use or float("inf"))):
            if s.price == 0:
                continue
            if s.cost_per_use is None:
                msgs.append(f"{s.name}: '{s.freq}' — 월 {s.price:,}원이 그대로 나가요")
            else:
                msgs.append(f"{s.name}: 1회 사용당 약 {s.cost_per_use:,.0f}원 ({s.freq} 기준)")
        return msgs

    # 도구 3: 중복 탐지
    def find_overlaps(self, subs):
        """③ 중복 탐지: 같은 분야(OTT·AI 등) 구독이 2개 이상인 곳 찾기"""
        groups = {}
        for s in subs:
            if s.category in NO_OVERLAP_CATEGORIES or s.price == 0:
                continue
            groups.setdefault(s.category, []).append(s)
        overlaps = {c: g for c, g in groups.items() if len(g) >= 2}
        msgs = [f"{c} 서비스가 {len(g)}개 겹칩니다: {', '.join(x.name for x in g)}"
                for c, g in overlaps.items()] or ["겹치는 카테고리가 없습니다."]
        return overlaps, msgs

    # 도구 4: 판단
    def decide(self, subs, overlaps):
        """④ 판단: 사용 빈도·1회 비용·중복을 보고 유지/다운그레이드/해지/확인 필요 판정"""
        decisions = {}
        for s in subs:
            if s.price == 0:
                decisions[s.name] = Decision(s, CHECK, "요금이 0원이에요. 다른 멤버십에 포함된 서비스인지 확인해 보세요", "요금 확인")
        for s in subs:
            if s.name not in decisions and s.uses <= self.low_use:
                decisions[s.name] = Decision(s, CANCEL, f"사용 빈도가 '{s.freq}'이에요. 거의 쓰지 않아요", "거의 안 씀" if s.uses == 0 else f"{s.freq}만 사용")
        for cat, group in overlaps.items():
            alive = [s for s in group if s.name not in decisions]
            if len(alive) < 2:
                continue
            best = min(alive, key=lambda x: x.cost_per_use)
            for s in alive:
                if s is not best:
                    decisions[s.name] = Decision(
                        s, CANCEL,
                        f"{cat.split(' ', 1)[1]} 구독이 겹쳐요. 가장 잘 쓰는 '{best.name}'만 남기고, 필요할 때 번갈아 구독하세요",
                        f"{best.name}랑 겹침")
        for s in subs:
            if s.name in decisions:
                continue
            cpu = s.cost_per_use
            if cpu >= self.cancel_cpu:
                decisions[s.name] = Decision(s, CANCEL, f"1회 이용에 약 {cpu:,.0f}원이 들어요", f"1회 {cpu:,.0f}원")
            elif cpu >= self.downgrade_cpu:
                decisions[s.name] = Decision(s, DOWNGRADE, f"1회 약 {cpu:,.0f}원. 저렴한 요금제나 가족 공유를 고려해 보세요", "요금제 낮추기")
            else:
                decisions[s.name] = Decision(s, KEEP, f"1회 약 {cpu:,.0f}원. 가성비 좋게 쓰고 있어요", "가성비 좋음")
        order = {CANCEL: 0, DOWNGRADE: 1, CHECK: 2, KEEP: 3}
        result = sorted(decisions.values(), key=lambda d: (order[d.verdict], -d.sub.price))
        counts = {v: sum(d.verdict == v for d in result) for v in (KEEP, DOWNGRADE, CANCEL)}
        return result, [f"{v} {n}개" for v, n in counts.items() if n]

    # 도구 5: 실행(해지 안내 + 리마인드 계획)
    def next_pay_date(self, day):
        """다음 결제일 날짜 계산 (이번 달 결제일이 지났으면 다음 달)"""
        t = self.today
        y, m = t.year, t.month
        d = min(day, calendar.monthrange(y, m)[1])
        if d < t.day:
            y, m = (y + 1, 1) if m == 12 else (y, m + 1)
            d = min(day, calendar.monthrange(y, m)[1])
        return date(y, m, d)

    def make_plan(self, decisions):
        """⑤ 계획: 해지 추천 목록, 아낄 수 있는 금액, 결제일 알림 순서 만들기"""
        saving = sum(d.sub.price for d in decisions if d.verdict == CANCEL) * 12
        upcoming = []
        for d in decisions:
            nd = self.next_pay_date(d.sub.pay_day)
            upcoming.append((d, nd, (nd - self.today).days))
        upcoming.sort(key=lambda x: x[2])
        n_cancel = sum(d.verdict == CANCEL for d in decisions)
        msgs = [f"해지 추천 서비스를 정리하면 1년에 {saving:,}원을 아낄 수 있어요.",
                f"해지 추천 {n_cancel}개에 해지 안내 링크를 연결했습니다.",
                "결제 전날 알림을 받을 수 있게 리마인드 일정을 준비했습니다."]
        return saving, upcoming, msgs

    # 도구 6: 예산 맞추기 — 월 예산을 넘으면 무엇부터 지울지 고르기
    def fit_budget(self, decisions, budget=0, max_count=0):
        """목표(월 예산, 최대 구독 개수)에 맞추기.
        해지 추천 → 요금제 낮추기 → 확인 필요 → 유지 순서로,
        같은 순서 안에서는 1회 사용당 비용이 비싼 것부터 골라 목표를 채울 때까지 뺍니다."""
        total, count = sum(d.sub.price for d in decisions), len(decisions)
        ok = lambda t, c: (not budget or t <= budget) and (not max_count or c <= max_count)
        if ok(total, count):
            return [], total
        order = {CANCEL: 0, DOWNGRADE: 1, CHECK: 2, KEEP: 3}
        pool = sorted(decisions, key=lambda d: (order[d.verdict], -(d.sub.cost_per_use or float("inf"))))
        picks = []
        for d in pool:
            if ok(total, count):
                break
            if d.sub.price == 0 and (not max_count or count <= max_count):
                continue                      # 0원짜리는 개수를 줄여야 할 때만 뺌
            picks.append(d)
            total, count = total - d.sub.price, count - 1
        # 뒤에서부터 다시 보며 빼지 않아도 목표를 지키면 되돌리기 (꼭 필요한 것만 남기기)
        for d in reversed(picks[:-1]):
            if ok(total + d.sub.price, count + 1):
                picks.remove(d)
                total, count = total + d.sub.price, count + 1
        return picks, total

    def run(self, subs):
        """에이전트 전체 실행: 인지 → 분석 → 중복 탐지 → 판단 → 계획"""
        r = AgentResult()
        r.monthly_total, m1 = self.perceive(subs)
        r.yearly_total = r.monthly_total * 12
        r.logs.append(("🔍 1단계 · 파악", m1))
        r.logs.append(("📊 2단계 · 분석", self.analyze(subs)))
        overlaps, m3a = self.find_overlaps(subs)
        r.decisions, m3b = self.decide(subs, overlaps)
        r.logs.append(("🧠 3단계 · 판단", m3a + m3b))
        r.yearly_saving, r.upcoming, m4 = self.make_plan(r.decisions)
        r.logs.append(("✅ 4단계 · 실행", m4))
        return r


def make_ics(items, today=None):
    """리마인드 캘린더 파일(.ics) 만들기.
    items: [(서비스명, 월 요금, 결제일, 다음 결제일)] → 결제 전날 오전 9시, 매월 반복"""
    today = today or kst_today()
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//subscription-diet-agent//KO",
             "CALSCALE:GREGORIAN"]
    for i, (name, price, pay_day, next_pay) in enumerate(items):
        remind = next_pay - timedelta(days=1)
        bymonthday = -1 if pay_day == 1 else pay_day - 1
        start = remind.strftime("%Y%m%d") + "T090000"
        end = remind.strftime("%Y%m%d") + "T091000"
        lines += [
            "BEGIN:VEVENT",
            f"UID:sda-{i}-{today.strftime('%Y%m%d')}@subscription-diet-agent",
            f"DTSTAMP:{today.strftime('%Y%m%d')}T000000",
            f"DTSTART:{start}", f"DTEND:{end}",
            f"RRULE:FREQ=MONTHLY;BYMONTHDAY={bymonthday}",
            f"SUMMARY:[구독 리마인드] 내일 {name} {price:,}원 결제 예정",
            f"DESCRIPTION:계속 쓸지\\, 해지할지 확인해 보세요. 해지 안내: {default_link(name)}",
            "BEGIN:VALARM", "ACTION:DISPLAY", "DESCRIPTION:구독 리마인드", "TRIGGER:PT0M", "END:VALARM",
            "END:VEVENT",
        ]
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines).encode("utf-8")


def dday(n):
    """오늘부터 결제일까지 남은 날 수를 'D-3' 같은 글자로"""
    return "오늘" if n == 0 else f"D-{n}"


# 아낀 돈을 실감 나게 바꿔 보기
FUN_ITEMS = [("☕ 아메리카노", 4500), ("🎬 영화 관람", 15000), ("🍗 치킨", 23000),
             ("🍣 오마카세", 80000), ("✈️ 제주 왕복 항공권", 120000)]


def fun_convert(amount):
    """금액을 '치킨 N마리'처럼 바꿔 줍니다. 1개 이상 살 수 있는 것 중 큰 것 두 가지"""
    can = [(n, amount // p) for n, p in FUN_ITEMS if amount // p >= 1]
    return " 또는 ".join(f"{n} {c}개" for n, c in can[-2:][::-1]) if can else ""




# ─────────────────────────────────────────────
# 3. 캐릭터 "알뜰냥" (직접 그린 SVG)
# ─────────────────────────────────────────────
INK, STRIPE, CREAM = "#2B2B2B", "#A4A9AF", "#F5F6F8"
COBALT, MUSTARD, GREEN, CORAL, PINK = "#2F5BEA", "#F2B705", "#2FA36B", "#F0614F", "#F48FB1"


def _cat_body(extra_back="", extra_front="", eyes="dot", body_rx=38, body_ry=30, head_rx=44,
              mouth="smile", feet=(62, 98)):
    """흰 몸에 점 눈, 이마와 꼬리에 회색 줄무늬가 있는 심플한 고양이
    body_rx/head_rx 로 뚱뚱·날씬 체형을, eyes/mouth 로 표정을 바꿀 수 있어요."""
    if eyes == "happy":     # 웃는 눈 ^ ^
        eye = (f'<path d="M62 68 q6 -8 12 0 M86 68 q6 -8 12 0" stroke="{INK}" stroke-width="3.2" fill="none" stroke-linecap="round"/>'
               f'<ellipse cx="58" cy="80" rx="6" ry="3.5" fill="{PINK}" opacity=".7"/>'
               f'<ellipse cx="102" cy="80" rx="6" ry="3.5" fill="{PINK}" opacity=".7"/>')
    elif eyes == "tired":   # 지친 눈 > <
        eye = (f'<path d="M62 61 l10 5 l-10 5 M98 61 l-10 5 l10 5" stroke="{INK}" stroke-width="3" fill="none" '
               f'stroke-linecap="round" stroke-linejoin="round"/>')
    elif eyes == "wink":
        eye = (f'<circle cx="68" cy="66" r="3.6" fill="{INK}"/>'
               f'<path d="M86 66 q5 -5 10 0" stroke="{INK}" stroke-width="3" fill="none" stroke-linecap="round"/>')
    elif eyes == "wide":
        eye = (f'<circle cx="68" cy="65" r="5" fill="{INK}"/><circle cx="92" cy="65" r="5" fill="{INK}"/>'
               f'<circle cx="69.5" cy="63.5" r="1.6" fill="#fff"/><circle cx="93.5" cy="63.5" r="1.6" fill="#fff"/>')
    else:
        eye = f'<circle cx="68" cy="66" r="3.6" fill="{INK}"/><circle cx="92" cy="66" r="3.6" fill="{INK}"/>'
    if mouth == "big":      # 활짝 웃는 입
        mouth_svg = f'<path d="M72 78 q8 10 16 0 Z" fill="{CORAL}" stroke="{INK}" stroke-width="2.4" stroke-linejoin="round"/>'
    elif mouth == "pant":   # 헥헥대는 입 (혀 내밀기)
        mouth_svg = (f'<ellipse cx="80" cy="82" rx="6" ry="5" fill="{INK}"/>'
                     f'<path d="M76 84 q4 9 8 0" fill="{PINK}" stroke="{INK}" stroke-width="2"/>')
    else:
        mouth_svg = f'<path d="M76 77 q4 4 8 0" stroke="{INK}" stroke-width="2.6" fill="none" stroke-linecap="round"/>'
    s = f'stroke="{INK}" stroke-width="3" stroke-linejoin="round" stroke-linecap="round"'
    hx = head_rx
    return f'''
    {extra_back}
    <path d="M118 132 Q150 128 146 100 Q144 88 134 92" fill="none" stroke="{INK}" stroke-width="11" stroke-linecap="round"/>
    <path d="M118 132 Q150 128 146 100 Q144 88 134 92" fill="none" stroke="#fff" stroke-width="6" stroke-linecap="round"/>
    <path d="M140 116 l7 -2 M143 104 l7 1" stroke="{STRIPE}" stroke-width="3" stroke-linecap="round"/>
    <ellipse cx="80" cy="{154 - body_ry}" rx="{body_rx}" ry="{body_ry}" fill="#fff" {s}/>
    <path d="M{80 - hx + 8} 52 L{80 - hx + 12} 22 L68 40 Z" fill="#fff" {s}/>
    <path d="M{80 + hx - 8} 52 L{80 + hx - 12} 22 L92 40 Z" fill="#fff" {s}/>
    <ellipse cx="80" cy="70" rx="{hx}" ry="36" fill="#fff" {s}/>
    <path d="M72 38 L73 47 M80 36 L80 46 M88 38 L87 47" stroke="{STRIPE}" stroke-width="3.2" stroke-linecap="round"/>
    {eye}
    {mouth_svg}
    <path d="M{80 - hx + 6} 72 l-14 -3 M{80 - hx + 6} 78 l-14 2 M{80 + hx - 6} 72 l14 -3 M{80 + hx - 6} 78 l14 2" stroke="{INK}" stroke-width="2" stroke-linecap="round"/>
    <ellipse cx="{feet[0]}" cy="150" rx="11" ry="6" fill="#fff" {s}/>
    <ellipse cx="{feet[1]}" cy="150" rx="11" ry="6" fill="#fff" {s}/>
    {extra_front}'''


def cat_svg(pose="coin", size=120):
    """알뜰냥 캐릭터 그림(SVG) — pose 에 따라 뚱뚱/날씬/동전/책/가위/알람/손 흔들기"""
    s = f'stroke="{INK}" stroke-width="3" stroke-linejoin="round" stroke-linecap="round"'
    paw = lambda x, y: f'<ellipse cx="{x}" cy="{y}" rx="9" ry="7" fill="#fff" {s}/>'
    if pose == "fat":       # 지출 증가: 뚱뚱해져서 힘든 고양이 (배에 구독 결제가 잔뜩)
        front = (
            # 허리띠가 터질 듯 + 단추 튕겨 나감
            f'<path d="M24 122 Q80 134 136 122" stroke="{CORAL}" stroke-width="7" fill="none" stroke-linecap="round"/>'
            f'<rect x="72" y="121" width="16" height="12" rx="2" fill="{MUSTARD}" {s}/>'
            f'<circle cx="146" cy="136" r="4" fill="{MUSTARD}" stroke="{INK}" stroke-width="2"/>'
            f'<path d="M136 132 l5 2 M138 140 l5 -1" stroke="{INK}" stroke-width="2" stroke-linecap="round"/>'
            # 배 위 구독 영수증 조각들
            f'<text x="48" y="112" font-size="11" font-weight="700" fill="{CORAL}">₩</text>'
            f'<text x="104" y="112" font-size="11" font-weight="700" fill="{CORAL}">₩</text>'
            f'<text x="76" y="148" font-size="11" font-weight="700" fill="{CORAL}">₩</text>'
            # 땀방울
            f'<path d="M126 44 q5 8 0 11 q-5 -3 0 -11 Z" fill="#7EC8F2" stroke="{INK}" stroke-width="1.8"/>'
            f'<path d="M30 52 q4 6 0 9 q-4 -3 0 -9 Z" fill="#7EC8F2" stroke="{INK}" stroke-width="1.8"/>'
            # 헥헥 김
            f'<path d="M98 88 q6 -2 8 2 q4 -4 9 0" stroke="{STRIPE}" stroke-width="2.4" fill="none" stroke-linecap="round"/>'
            + paw(30, 112) + paw(130, 112))
        body = _cat_body(extra_front=front, eyes="tired", mouth="pant",
                         body_rx=58, body_ry=36, head_rx=50, feet=(48, 112))
    elif pose == "slim":    # 지출 감소: 날씬해져서 행복한 고양이 (줄자로 허리 재기)
        front = (
            # 초록 줄자를 허리에 두름
            f'<path d="M54 128 Q80 136 106 128" stroke="{GREEN}" stroke-width="7" fill="none" stroke-linecap="round"/>'
            f'<path d="M62 129 v4 M70 131 v4 M78 132 v4 M86 132 v4 M94 131 v4" stroke="#fff" stroke-width="1.6"/>'
            f'<path d="M106 128 q14 4 12 18" stroke="{GREEN}" stroke-width="5" fill="none" stroke-linecap="round"/>'
            # 반짝이 + 하트
            f'<path d="M24 40 l3 7 l7 3 l-7 3 l-3 7 l-3 -7 l-7 -3 l7 -3 Z" fill="{MUSTARD}"/>'
            f'<path d="M140 30 l2 5 l5 2 l-5 2 l-2 5 l-2 -5 l-5 -2 l5 -2 Z" fill="{MUSTARD}"/>'
            f'<path d="M134 62 c-4 -6 -12 -1 -6 6 l6 5 l6 -5 c6 -7 -2 -12 -6 -6 Z" fill="{PINK}" stroke="{INK}" stroke-width="1.6"/>'
            # 만세 하는 앞발
            + f'<ellipse cx="36" cy="104" rx="8" ry="7" fill="#fff" {s}/>'
            + f'<ellipse cx="124" cy="104" rx="8" ry="7" fill="#fff" {s}/>'
            + f'<path d="M44 110 L56 118 M116 110 L104 118" {s}/>')
        body = _cat_body(extra_front=front, eyes="happy", mouth="big",
                         body_rx=26, body_ry=32, head_rx=42, feet=(68, 92))
    elif pose == "coin":    # 홈: 동전 안기
        front = (f'<circle cx="80" cy="120" r="17" fill="{MUSTARD}" {s}/>'
                 f'<text x="80" y="127" text-anchor="middle" font-size="18" font-weight="700" fill="{INK}">₩</text>'
                 + paw(62, 116) + paw(98, 116))
        body = _cat_body(extra_front=front)
    elif pose == "book":    # 가계부: 기록하기
        front = (f'<rect x="40" y="108" width="80" height="40" rx="3" fill="{COBALT}" {s}/>'
                 f'<path d="M80 108 L80 148" {s}/>'
                 f'<path d="M48 118 h24 M48 127 h20 M48 136 h24 M88 118 h24 M88 127 h18" stroke="#fff" stroke-width="2.5" stroke-linecap="round"/>'
                 f'<path d="M110 104 L124 78" stroke="{GREEN}" stroke-width="6" stroke-linecap="round"/>'
                 + paw(52, 108) + paw(110, 106))
        body = _cat_body(extra_front=front)
    elif pose == "scissors":  # 해지: 가위로 자르기
        front = (f'<g transform="rotate(-14 128 112)"><rect x="106" y="98" width="42" height="28" rx="4" fill="{CORAL}" {s}/>'
                 f'<path d="M112 112 h30" stroke="#fff" stroke-width="2.5" stroke-dasharray="4 4"/></g>'
                 f'<circle cx="96" cy="132" r="6" fill="#fff" {s}/><circle cx="108" cy="138" r="6" fill="#fff" {s}/>'
                 f'<path d="M100 128 L122 108 M104 134 L126 114" {s}/>'
                 f'<path d="M136 84 l6 -8 M146 94 l9 -2" stroke="{MUSTARD}" stroke-width="3" stroke-linecap="round"/>'
                 + paw(96, 118))
        body = _cat_body(extra_front=front, eyes="wink")
    elif pose == "alarm":   # 알림: 알람시계
        front = (f'<circle cx="116" cy="112" r="18" fill="{CORAL}" {s}/><circle cx="116" cy="112" r="12" fill="#fff" {s}/>'
                 f'<path d="M116 105 v7 l5 3" {s}/>'
                 f'<circle cx="104" cy="94" r="5" fill="{CORAL}" {s}/><circle cx="128" cy="94" r="5" fill="{CORAL}" {s}/>'
                 f'<path d="M140 92 l7 -6 M144 104 l9 0 M134 82 l2 -8" stroke="{CORAL}" stroke-width="3" stroke-linecap="round"/>'
                 + paw(100, 122))
        body = _cat_body(extra_front=front, eyes="wide")
    else:                   # 기본: 손 흔들기
        front = paw(64, 122) + f'<ellipse cx="112" cy="92" rx="9" ry="7" fill="#fff" {s}/>' \
                + f'<path d="M124 82 q5 -4 4 -10 M128 92 q6 -1 8 -6" stroke="{PINK}" stroke-width="3" fill="none" stroke-linecap="round"/>'
        body = _cat_body(extra_front=front)
    body = " ".join(line.strip() for line in body.splitlines() if line.strip())   # 마크다운이 코드로 읽지 않도록 한 줄로
    return f'<svg width="{size}" height="{size}" viewBox="0 0 160 165" xmlns="http://www.w3.org/2000/svg">{body}</svg>'


def cat_says(pose, message, sub="", hero=False):
    """알뜰냥 + 말풍선 HTML. hero=True 이면 홈 화면처럼 알뜰냥을 크게 가운데에 보여 줘요."""
    sub_html = f'<div class="bub-sub">{sub}</div>' if sub else ""
    box, size = ("hero", 150) if hero else ("catrow", 96)
    return (f'<div class="{box}"><div class="catimg pose-{pose}">{cat_svg(pose, size)}</div>'
            f'<div class="bubble"><div class="bub-main">{message}</div>{sub_html}</div></div>')


# 알뜰냥의 오늘의 한마디 (날짜마다 바뀌어요)
CAT_TIPS = [
    "OTT는 한 달씩 번갈아 구독하면 반값이에요 📺",
    "무료 체험은 가입하자마자 해지 예약부터 걸어 두세요 ⏰",
    "가족·친구와 공유하면 1인당 요금이 확 줄어요 👨‍👩‍👧",
    "연간 결제가 월 결제보다 싼지 한 번 비교해 보세요 📅",
    "통신사·카드 혜택에 이미 포함된 구독이 있는지 확인해요 📱",
    "한 달에 한 번도 안 연 앱은 과감히 정리해요 ✂️",
    "결제일 전날 알림을 켜 두면 깜빡 결제를 막을 수 있어요 🔔",
]


# ─────────────────────────────────────────────
# 4. 월별 기록(가계부) 도우미
# ─────────────────────────────────────────────
import json
import hashlib
from pathlib import Path

# ─────────────────────────────────────────────
# 4-1. 구글 계정 기록 저장 (선택 기능)
#   .streamlit/secrets.toml 에 [auth] 설정이 있을 때만 켜져요.
#   계정마다 data/users/<이메일 해시>.json 파일 하나에 기록을 저장해요.
# ─────────────────────────────────────────────
USERS_DIR = Path(__file__).parent / "data" / "users"


def auth_ready(st):
    """구글 로그인 설정(secrets 의 [auth])이 있는지 확인"""
    try:
        return "auth" in st.secrets
    except Exception:
        return False


def _user_path(email):
    """계정별 기록 파일 경로 (이메일은 해시로 바꿔 파일 이름에 실명이 남지 않게)"""
    return USERS_DIR / (hashlib.sha256(email.strip().lower().encode()).hexdigest()[:24] + ".json")


def load_user_state(email):
    """로그인한 계정의 저장된 기록 불러오기"""
    p = _user_path(email)
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
    except Exception:
        return None


def save_user_state(email, state):
    """로그인한 계정의 기록 저장하기"""
    USERS_DIR.mkdir(parents=True, exist_ok=True)
    _user_path(email).write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")


# ─────────────────────────────────────────────
# 4-1-b. 생성형 AI (Google Gemini) — 캡처·문자 읽기 + 알뜰냥 상담
#   · API 키는 .streamlit/secrets.toml (또는 Streamlit Cloud의 Secrets)에 GEMINI_API_KEY 로만 넣어요.
#     코드·GitHub·제출 파일에는 절대 넣지 않아요.
#   · 결제 정보를 등록하지 않은 무료 키를 쓰면 한도를 넘어도 요금이 청구되지 않고 잠시 멈출 뿐이에요.
#   · 무료 한도를 아끼려고 1인당 하루 횟수 + 앱 전체 하루 횟수를 제한해요.
# ─────────────────────────────────────────────
AI_PER_USER_DAY = 5       # 한 사람이 하루에 쓸 수 있는 AI 횟수
AI_TOTAL_DAY = 200        # 앱 전체가 하루에 쓸 수 있는 AI 횟수 (무료 한도 보호)
AI_FALLBACK_MODEL = "gemini-3.5-flash"
ALL_SERVICES = [n for names in CATEGORIES.values() for n in names]


def ai_key(st):
    """Gemini API 키를 secrets 에서 읽어요 (코드에 키를 적지 않음)"""
    try:
        return str(st.secrets.get("GEMINI_API_KEY", "") or "").strip()
    except Exception:
        return ""


def _pick_model(client, preferred=""):
    """쓸 모델 후보를 순서대로 골라요: 설정한 모델 → 최신 정식 flash → flash-lite.
    한 모델이 붐비거나(503) 막혀 있으면(404) 다음 후보로 넘어가요."""
    picks = [preferred] if preferred else []
    try:
        full, lite = [], []
        for m in client.models.list():
            n = (getattr(m, "name", "") or "").replace("models/", "")
            acts = getattr(m, "supported_actions", None) or []
            if "generateContent" not in acts or "flash" not in n or "preview" in n or any(
                    x in n for x in ("image", "tts", "live", "audio", "exp", "thinking")):
                continue
            (lite if "lite" in n else full).append(n)

        def ver(n):
            """모델 이름에서 버전 숫자(예: gemini-3.5 → 3.5)를 꺼내 최신순 정렬에 사용"""
            mm = re.search(r"gemini-(\d+(?:\.\d+)?)", n)
            return float(mm.group(1)) if mm else 0.0
        full.sort(key=ver, reverse=True)
        lite.sort(key=ver, reverse=True)
        picks += full[:3] + lite[:2]
    except Exception:
        pass
    picks.append(AI_FALLBACK_MODEL)
    return list(dict.fromkeys(picks))          # 중복 없이 순서 유지


import sys
# 최근 실패한 모델 → 시각 (10분 동안은 뒤로 미뤄요). 화면을 새로 그려도 유지되게 sys에 보관
_AI_SLOW = sys.__dict__.setdefault("_sda_ai_slow", {})


def _generate(client, models, contents, config):
    """후보 모델을 차례로 시도해요. 붐비거나 응답이 늦은 모델은 10분 동안 건너뛰어요."""
    models = list(models) if isinstance(models, (list, tuple)) else [models]
    now = time.time()
    ok = [m for m in models if now - _AI_SLOW.get(m, 0) > 600]
    order = ok + [m for m in models if m not in ok]
    last = None
    for m in order:
        try:
            res = client.models.generate_content(model=m, contents=contents, config=config)
            _AI_SLOW.pop(m, None)
            return res
        except Exception as e:
            last = e
            t = str(e)
            if any(c in t for c in ("API_KEY_INVALID", "PERMISSION_DENIED", "API key not valid")):
                raise                          # 키 문제는 다른 모델로 바꿔도 안 돼요
            _AI_SLOW[m] = time.time()
    raise last


def _extract_json(text):
    """AI 답변 글에서 JSON 배열 부분만 꺼내 파이썬 목록으로"""
    text = (text or "").strip()
    m = re.search(r"\[.*\]", text, re.S)
    try:
        return json.loads(m.group(0) if m else text)
    except Exception:
        return []


def ai_read_subscriptions(client, model, image=None, mime="image/png", text=""):
    """결제 문자·구독 화면 캡처를 읽어서 [{name, price, pay_day, plan}] 목록으로 돌려줘요"""
    from google.genai import types
    prompt = (
        "너는 구독 관리 앱의 도우미야. 아래 이미지나 글(카드 결제 문자, 앱스토어 구독 화면, 영수증 등)에서 "
        "'정기 구독' 결제만 찾아 JSON 배열로만 답해. 다른 말은 쓰지 마.\n"
        '형식: [{"name": 서비스명, "price": 월 요금(원, 정수), "pay_day": 결제일(1~31, 모르면 null), '
        '"plan": 요금제 이름(모르면 null)}]\n'
        f"서비스명이 다음 목록 중 하나와 같다면 반드시 목록의 이름 그대로 써: {', '.join(ALL_SERVICES)}\n"
        "연간 결제면 12로 나눈 월 금액으로 적어. 구독이 아닌 일반 결제(편의점, 식당 등)는 빼. "
        "카드번호·계좌번호 같은 개인정보는 절대 출력하지 마. 찾은 게 없으면 []."
    )
    parts = [prompt]
    if image is not None:
        parts.append(types.Part.from_bytes(data=image, mime_type=mime))
    if text.strip():
        parts.append("입력한 글:\n" + text.strip()[:4000])
    res = _generate(
        client, model, parts,
        types.GenerateContentConfig(response_mime_type="application/json", temperature=0.1))
    rows = []
    for r in _extract_json(res.text):
        if not isinstance(r, dict) or not r.get("name"):
            continue
        try:
            price = int(float(str(r.get("price") or 0).replace(",", "")))
        except Exception:
            price = 0
        try:
            day = int(r.get("pay_day")) if r.get("pay_day") else None
        except Exception:
            day = None
        rows.append({"name": str(r["name"]).strip()[:40], "price": max(0, price),
                     "pay_day": day if day and 1 <= day <= 31 else None,
                     "plan": (str(r.get("plan")).strip()[:30] if r.get("plan") else None)})
    return rows


def ai_cat_advice(client, model, question, context):
    """알뜰냥 말투로 구독 상담"""
    from google.genai import types
    prompt = (
        "너는 구독료 다이어트를 도와주는 고양이 캐릭터 '알뜰냥'이야. 친근한 반말 대신 다정한 존댓말을 쓰고, "
        "문장 끝에 가끔 '냥'을 붙여. 아래 사용자의 실제 구독 정보와 앱의 계산 결과만 근거로 답해. "
        "모르는 가격이나 사실은 지어내지 말고 '공식 페이지에서 확인해 보세요'라고 해. "
        "답은 4~6문장, 구체적인 서비스 이름과 금액을 넣어 실천할 수 있게.\n\n"
        f"[사용자 구독 정보]\n{context}\n\n[질문]\n{question.strip()[:500]}"
    )
    res = _generate(client, model, prompt, types.GenerateContentConfig(temperature=0.6))
    return (res.text or "").strip()


# ─────────────────────────────────────────────
# 4-2. 효과음 · 알림 (브라우저에서 소리를 직접 만들어요. 소리 파일 필요 없음)
#   상단 메뉴 = "냐옹~", 나머지 버튼 = 작고 부드러운 "톡", 리마인드 = "딩동"
# ─────────────────────────────────────────────
SOUND_JS = """
<script>
(function () {
  const P = window.parent, D = P.document;
  const S = P.__sda = P.__sda || {};
  S.cfg = __CFG__;
  if (!S.ready) {
    S.ready = true;
    let ctx = null;
    const ac = () => {
      if (!ctx) ctx = new (P.AudioContext || P.webkitAudioContext)();
      if (ctx.state === "suspended") ctx.resume();
      return ctx;
    };
    S.running = () => !!ctx && ctx.state === "running";
    // 고양이 목소리 한 번 내기: 톱니파를 목소리처럼 걸러서 음높이 곡선(pitch)을 따라가게 함
    //   pitch: [[시간(초), 주파수], ...], form: 입 모양 필터 [[시간, 주파수], ...]
    const voice = (pitch, form, dur, vol, vib) => {
      const c = ac(), t = c.currentTime;
      const o = c.createOscillator(), f = c.createBiquadFilter(), g = c.createGain();
      o.type = "sawtooth";
      pitch.forEach(([s, hz], i) => i ? o.frequency.linearRampToValueAtTime(hz, t + s) : o.frequency.setValueAtTime(hz, t));
      if (vib) {                       // 떨림(골골·트릴)
        const l = c.createOscillator(), lg = c.createGain();
        l.frequency.value = vib[0]; lg.gain.value = vib[1];
        l.connect(lg); lg.connect(o.frequency); l.start(t); l.stop(t + dur + 0.05);
      }
      f.type = "bandpass"; f.Q.value = 5;
      form.forEach(([s, hz], i) => i ? f.frequency.linearRampToValueAtTime(hz, t + s) : f.frequency.setValueAtTime(hz, t));
      g.gain.setValueAtTime(0.0001, t);
      g.gain.exponentialRampToValueAtTime(vol, t + Math.min(0.05, dur / 4));
      g.gain.linearRampToValueAtTime(vol * 0.65, t + dur * 0.6);
      g.gain.exponentialRampToValueAtTime(0.0001, t + dur);
      o.connect(f); f.connect(g); g.connect(c.destination);
      o.start(t); o.stop(t + dur + 0.02);
    };
    S.cats = {
      // 냐옹~ (기본)
      meow:  () => voice([[0, 560], [0.12, 820], [0.32, 640], [0.55, 430]], [[0, 1000], [0.15, 1700], [0.55, 800]], 0.6, 0.2),
      // 냥! (짧고 높게)
      nyang: () => voice([[0, 760], [0.07, 980], [0.2, 700]], [[0, 1400], [0.08, 2000], [0.2, 1200]], 0.22, 0.18),
      // 미야아~옹 (길게 늘이는 소리)
      miaow: () => voice([[0, 480], [0.15, 700], [0.45, 760], [0.75, 520], [0.95, 380]], [[0, 900], [0.2, 1500], [0.6, 1700], [0.95, 700]], 1.0, 0.18),
      // 냐? (끝이 올라가는 물음)
      nya:   () => voice([[0, 600], [0.12, 560], [0.3, 900]], [[0, 1200], [0.3, 1900]], 0.32, 0.17),
      // 므르릉 (트릴)
      mrrp:  () => voice([[0, 420], [0.1, 520], [0.28, 600]], [[0, 700], [0.28, 1300]], 0.3, 0.15, [28, 40]),
      // 골골골 (낮게 그르릉)
      purr:  () => voice([[0, 95], [0.7, 90]], [[0, 300], [0.7, 260]], 0.75, 0.22, [24, 18]),
      // 냥냥 (두 번)
      nyang2: () => { S.cats.nyang(); setTimeout(() => S.cats.nyang(), 190); },
    };
    // 메뉴마다 어울리는 소리 + 같은 소리가 연달아 나오지 않게
    const byMenu = {"홈": "meow", "구독": "nya", "해지": "nyang2", "가계부": "purr", "알림": "mrrp"};
    const pool = Object.keys(S.cats);
    let last = "";
    S.meow = (label) => {
      let k = Object.keys(byMenu).find((m) => (label || "").includes(m));
      k = k ? byMenu[k] : "";
      if (!k || k === last || Math.random() < 0.35) {   // 가끔은 랜덤 소리로 깜짝
        const opts = pool.filter((p) => p !== last);
        k = opts[Math.floor(Math.random() * opts.length)];
      }
      last = k;
      S.cats[k]();
    };
    // 톡 : 아주 짧고 작은 소리
    S.tick = () => {
      const c = ac(), t = c.currentTime;
      const o = c.createOscillator(), g = c.createGain();
      o.type = "sine";
      o.frequency.setValueAtTime(720, t);
      o.frequency.exponentialRampToValueAtTime(480, t + 0.07);
      g.gain.setValueAtTime(0.0001, t);
      g.gain.exponentialRampToValueAtTime(0.06, t + 0.01);
      g.gain.exponentialRampToValueAtTime(0.0001, t + 0.09);
      o.connect(g); g.connect(c.destination);
      o.start(t); o.stop(t + 0.1);
    };
    // 딩동 : 리마인드 알림
    S.chime = () => {
      const c = ac(), t = c.currentTime;
      [[988, 0], [784, 0.22]].forEach(([fr, d]) => {
        const o = c.createOscillator(), g = c.createGain();
        o.type = "sine"; o.frequency.value = fr;
        g.gain.setValueAtTime(0.0001, t + d);
        g.gain.exponentialRampToValueAtTime(0.16, t + d + 0.02);
        g.gain.exponentialRampToValueAtTime(0.0001, t + d + 0.7);
        o.connect(g); g.connect(c.destination);
        o.start(t + d); o.stop(t + d + 0.75);
      });
    };
    D.addEventListener("click", (e) => {
      const b = e.target.closest("button, [role=checkbox], [role=switch], label, a.btn");
      if (!b) return;
      if ((b.innerText || "").includes("브라우저 알림 허용") && "Notification" in P) {
        P.Notification.requestPermission();
      }
      if (S.pendingChime && S.cfg.remind_sound) { S.pendingChime = false; S.chime(); return; }
      if (!S.cfg.sfx) return;
      if (b.closest('[data-testid="stButtonGroup"]')) S.meow(b.innerText);
      else if (b.closest('.st-key-gear')) S.cats.mrrp();
      else S.tick();
    }, true);
  }
  // 결제 리마인드: 같은 알림은 하루 한 번만
  const due = __DUE__;
  const fresh = due.filter((r) => {
    const k = "sda_notified_" + r.key;
    try { if (P.localStorage.getItem(k)) return false; P.localStorage.setItem(k, "1"); } catch (e) {}
    return true;
  });
  if (fresh.length) {
    if (S.cfg.remind_sound) {
      try { S.chime(); } catch (e) {}
      S.pendingChime = !S.running();   // 브라우저가 자동 재생을 막으면 다음 클릭 때 울려요
    }
    if (S.cfg.remind_popup && "Notification" in P && P.Notification.permission === "granted") {
      fresh.forEach((r) => new P.Notification(r.title, { body: r.body }));
    }
  }
})();
</script>
"""

STORAGE_KEY = "subscription_diet_agent_v6"
UPDATES_CSV = Path(__file__).parent / "data" / "updates.csv"
LAST_CHECK = Path(__file__).parent / "data" / "last_check.txt"


def month_key(d):
    """날짜를 '2026-12' 같은 달 키로"""
    return f"{d.year}-{d.month:02d}"


def shift_month(key, n):
    """달 키를 n달 앞/뒤로 옮겨요 (예: '2026-01', -1 → '2025-12')"""
    y, m = map(int, key.split("-"))
    m += n
    while m <= 0:
        y, m = y - 1, m + 12
    while m > 12:
        y, m = y + 1, m - 12
    return f"{y}-{m:02d}"


def months_between(a, b):
    """a월부터 b월까지 몇 달(같은 달이면 1)"""
    ya, ma = map(int, a.split("-"))
    yb, mb = map(int, b.split("-"))
    return (yb - ya) * 12 + (mb - ma) + 1


def sample_state(today):
    """시연용 예시 데이터: 금액과 지난 기록은 모두 가상입니다"""
    cur = month_key(today)
    subs = {}
    for n, c, p, f, d in SAMPLE_DATA:
        plan, p = default_plan(n)                    # 예시도 기본 요금제 가격으로
        subs[n] = {"cat": c, "price": p, "plan": plan, "freq": f, "day": d, "link": default_link(n), "status": "active"}
    subs["Midjourney"] = {"cat": "🤖 AI·LLM", "price": 14000, "freq": "월 1~2회", "day": 9,
                          "link": default_link("Midjourney"), "status": "cancelled", "cancelled": cur}
    # 가상의 지난 5개월: 지금 구독 + 이번 달에 끊은 Midjourney + 그때만 쓰던 구독
    base = {n: {"cat": v["cat"], "price": v["price"], "plan": v.get("plan", "")}
            for n, v in subs.items() if v["status"] == "active"}
    base["Midjourney"] = {"cat": "🤖 AI·LLM", "price": 14000, "plan": ""}
    extra = [["왓챠", "멜론"], ["왓챠", "멜론", "디즈니+"], ["왓챠"], ["왓챠", "디즈니+"], ["디즈니+"]]
    snaps, history, prev = {}, {}, None
    for i, names in enumerate(extra):
        mk = shift_month(cur, -(5 - i))
        ms = dict(base)
        for n in names:
            plan, price = default_plan(n)
            ms[n] = {"cat": next(c for c, ns in CATEGORIES.items() if n in ns), "price": price, "plan": plan}
        cut = {n: prev[n]["price"] for n in prev if n not in ms} if prev else {}
        snaps[mk] = {"subs": ms, "cut": cut}
        history[mk] = sum(v["price"] for v in ms.values())
        prev = ms
    return {"subs": subs, "custom": [], "history": history, "snaps": snaps, "sample": True}


def active_total(state):
    """해지하지 않은 구독의 월 요금 합계"""
    return sum(v["price"] for v in state["subs"].values() if v.get("status", "active") == "active")


def load_updates():
    """요금 변경 소식(data/updates.csv)을 읽어요"""
    rows = []
    if UPDATES_CSV.exists():
        import csv
        with UPDATES_CSV.open(encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
    last = LAST_CHECK.read_text(encoding="utf-8").strip() if LAST_CHECK.exists() else ""
    return list(reversed(rows)), last


# ─────────────────────────────────────────────
# 5. 화면 (Streamlit) — 앱 스타일, PC·모바일 겸용
# ─────────────────────────────────────────────
PASTEL_BG, P_PINK, P_PINK_D, P_LAV, P_LAV_D, P_MINT, P_MINT_D, P_LINE, P_TEXT, P_SUB = (
    "#FFFFFF", "#FFE9ED", "#F83758", "#FFF1F3", "#232327", "#EAF7F0", "#1E9E62", "#EFEFF2", "#232327", "#8A8A8F")
P_BOX = "#F4F4F6"   # 안쪽 상자 색 (연한 회색)
CSS = f"""
<style>
@import url('https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/dist/web/static/pretendard.min.css');
.stApp {{background:{PASTEL_BG};}}
.stApp p, .stApp span, .stApp label, .stApp div, .stApp button, .stApp input {{font-family:'Pretendard', sans-serif;}}
.stApp [data-testid="stIconMaterial"], .stApp .material-symbols-rounded {{font-family:'Material Symbols Rounded' !important;}}
header[data-testid="stHeader"] {{display:none;}}
[data-testid="stVegaLiteChart"], [data-testid="stArrowVegaLiteChart"] {{background:{P_BOX}; border-radius:24px; padding:8px 0 2px; border:0; overflow:hidden;}}
iframe[title="streamlit_js_eval.streamlit_js_eval"] {{display:none;}}
div[data-testid="stElementContainer"]:has(iframe[title="streamlit_js_eval.streamlit_js_eval"]) {{display:none;}}
.sec {{font-family:'Pretendard', sans-serif !important; font-weight:800; font-size:1.05rem; color:{P_TEXT}; margin:10px 2px 6px;}}
.block-container {{max-width:520px; padding-top:1.2rem; padding-bottom:3rem;}}
.apptitle {{display:flex; justify-content:space-between; align-items:center; margin-bottom:6px;}}
.apptitle .t {{font-family:'Pretendard', sans-serif !important; font-weight:800; font-size:1.45rem; color:{P_PINK_D};}}
.apptitle .d {{font-size:.8rem; color:{P_SUB}; background:{P_BOX}; padding:3px 10px; border-radius:999px;}}
.catrow {{display:flex; align-items:center; gap:8px; background:{P_BOX}; border-radius:16px; padding:10px 14px;
          margin:8px 0 14px;}}
.catimg {{flex:0 0 96px;}}
.bubble {{position:relative; background:{P_PINK}; border-radius:14px; padding:10px 14px; flex:1;}}
.bubble:before {{content:""; position:absolute; left:-8px; top:22px; border:8px solid transparent;
                 border-right-color:{P_PINK}; border-left:0;}}
.bub-main {{font-family:'Pretendard', sans-serif !important; font-weight:800; font-size:1.05rem; color:{P_TEXT}; line-height:1.35;}}
.bub-sub {{font-size:.82rem; color:{P_SUB}; margin-top:3px;}}
.hero {{display:block; position:relative; overflow:hidden; border-radius:20px; padding:14px 16px 16px; margin:8px 0 14px; text-align:center;
        background:radial-gradient(circle at 88% 12%, rgba(255,255,255,.22) 0 60px, transparent 61px),
                   radial-gradient(circle at 6% 92%, rgba(255,255,255,.16) 0 46px, transparent 47px),
                   linear-gradient(120deg, #F8637E 0%, #FD8EA2 100%);}}
.hero .catimg {{display:flex; justify-content:center;}}
.hero .bubble {{margin-top:6px; background:rgba(255,255,255,.18); border:1.5px solid rgba(255,255,255,.75);}}
.hero .bubble:before {{left:50%; top:-8px; margin-left:-8px; border:8px solid transparent; border-bottom-color:rgba(255,255,255,.75); border-top:0;}}
.hero .bub-main {{color:#fff;}}
.hero .bub-sub {{color:rgba(255,255,255,.9);}}
.tip {{background:{P_LAV}; color:{P_LAV_D}; border-radius:18px; padding:10px 14px; font-size:.85rem; margin:0 0 14px;}}
@keyframes bob {{0%,100% {{transform:translateY(0)}} 50% {{transform:translateY(-4px)}}}}
@keyframes wobble {{0%,100% {{transform:rotate(0)}} 25% {{transform:rotate(-3deg)}} 75% {{transform:rotate(3deg)}}}}
@keyframes jump {{0%,100% {{transform:translateY(0) scale(1)}} 40% {{transform:translateY(-10px) scale(1.04)}}}}
.catimg svg {{animation:bob 2.4s ease-in-out infinite;}}
.pose-fat svg {{animation:wobble 1.6s ease-in-out infinite; transform-origin:50% 90%;}}
.pose-slim svg {{animation:jump 1.2s ease-in-out infinite;}}
.tiles {{display:grid; grid-template-columns:1fr 1fr; gap:10px; margin:6px 0 14px;}}
.tile {{background:{P_BOX}; border-radius:14px; padding:12px 14px;}}
.tile:nth-child(1) {{background:{P_LAV};}}
.tile:nth-child(2) {{background:{P_BOX};}}
.tile .l {{font-size:.75rem; color:{P_SUB};}}
.tile .n {{font-family:'Pretendard', sans-serif !important; font-weight:800; font-size:1.3rem; color:{P_TEXT}; margin-top:2px;}}
.tile .n.good {{color:{P_MINT_D};}}
.tile .n.blue {{color:{P_LAV_D};}}
.gauge {{height:12px; border-radius:8px; background:{P_PINK}; overflow:hidden; margin-top:6px;}}
.gauge div {{height:100%; background:{P_MINT_D}; border-radius:8px;}}
.card {{background:{P_BOX}; border-radius:16px; padding:14px 16px; margin-bottom:14px;}}
.card h4 {{margin:0 0 8px; font-family:'Pretendard', sans-serif !important; font-weight:800; font-weight:400; font-size:1.05rem; color:{P_TEXT};}}
.row {{display:flex; justify-content:space-between; align-items:center; padding:9px 0;
       border-bottom:2px solid #FFFFFF; font-size:.92rem;}}
.row:last-child {{border-bottom:0;}}
.csec {{border-radius:14px; padding:10px 14px 4px; margin:8px 0;}}
.csec-h {{display:flex; justify-content:space-between; align-items:center; font-weight:800; font-size:.95rem; padding:2px 0 6px; border-bottom:2px solid #FFFFFF;}}
.csec-h i {{display:inline-block; width:10px; height:10px; border-radius:50%; margin-right:6px;}}
.csec-h .sub {{font-size:.75rem; color:{P_SUB}; font-weight:400;}}
.csec .row .sub {{font-size:.75rem; color:{P_SUB};}}
.csec .pill {{background:#ffffff;}}
.mchart {{background:{P_BOX}; border-radius:16px; padding:14px 16px 10px; margin:4px 0 14px;}}
.mc-h {{display:flex; justify-content:space-between; align-items:flex-start; margin-bottom:10px;}}
.mc-l {{font-size:.85rem; color:{P_SUB}; font-weight:700;}}
.mc-n {{font-size:1.5rem; font-weight:800; color:{P_TEXT};}}
.chg {{font-size:.75rem; font-weight:700; border-radius:999px; padding:4px 10px; background:#fff;}}
.chg.down {{color:{P_MINT_D};}}
.chg.up {{color:{P_PINK_D};}}
.mc-plot {{height:170px; padding:22px 0 22px;}}
.mc-in {{position:relative; height:100%; display:flex; align-items:flex-end; gap:10px;}}
.mb {{position:relative; flex:1; height:100%; display:flex; flex-direction:column; justify-content:flex-end; align-items:center;}}
.mb .bar {{position:relative; flex-shrink:0; width:70%; max-width:38px; border-radius:10px; background:#E2E2E8; transition:height .4s;}}
.mb .v {{position:absolute; left:50%; transform:translateX(-50%); top:-18px; font-size:.68rem; color:{P_SUB}; white-space:nowrap;}}
.mb .m {{position:absolute; bottom:-20px; font-size:.75rem; color:{P_SUB};}}
.mb.now .bar {{background:linear-gradient(180deg, #FD8EA2 0%, {P_PINK_D} 100%);}}
.mb.now .v {{color:{P_PINK_D}; font-weight:800; font-size:.78rem;}}
.mb.now .m {{color:{P_PINK_D}; font-weight:800;}}
.ref {{position:absolute; left:0; right:0; border-top:1.5px dashed #C9C9D1; z-index:1; pointer-events:none;}}
.ref span {{position:absolute; right:0; top:-16px; font-size:.62rem; color:{P_SUB}; background:{P_BOX}; padding:0 4px;}}
.ref.bud {{border-top-color:{P_PINK_D};}}
.ref span {{display:none;}}
.mc-leg {{font-size:.72rem; color:{P_PINK_D}; margin-top:2px;}}
.mc-leg i {{display:inline-block; width:16px; border-top:1.5px dashed {P_PINK_D}; vertical-align:middle; margin-right:5px;}}
.vp {{display:inline-block; font-size:.68rem; font-weight:700; border-radius:999px; padding:2px 8px; vertical-align:2px;}}
.vp.cut {{background:#FFE4E9; color:#D61F45;}}
.vp.down {{background:#EDE9FE; color:#6D28D9;}}
.vp.chk {{background:#E5E7EB; color:#4B5563;}}
.vp.keep {{background:#DCFCE7; color:#15803D;}}
/* 가계부 달 이동 줄: 가운데(📅 달 고르기)를 넓게, 휴대폰에서도 한 줄 */
.st-key-ledbar [data-testid="stHorizontalBlock"] {{flex-wrap:nowrap !important; gap:.5rem;}}
.st-key-ledbar [data-testid="stColumn"] {{min-width:0 !important; flex:1 1 0 !important;}}
.st-key-ledbar [data-testid="stColumn"]:nth-child(2) {{flex:3 1 0 !important;}}
.scard {{background:{P_BOX}; border-radius:16px; padding:12px; height:205px; overflow:hidden; display:flex; flex-direction:column; gap:3px; text-align:left;}}
.scard.hot {{box-shadow:inset 0 0 0 2px #FFC2CF;}}
.scard .top {{display:flex; justify-content:space-between; align-items:center;}}
.scard .cat {{font-size:1rem;}}
.scard .t {{font-weight:800; font-size:1.15rem; color:{P_TEXT}; margin-top:4px;}}
.scard .p {{font-weight:800; font-size:1rem; color:{P_PINK_D};}}
.scard .why, .scard .date, .scard .t {{white-space:nowrap; overflow:hidden; text-overflow:ellipsis;}}
.scard .why {{font-size:.75rem; color:{P_SUB};}}
.scard .p .plan {{font-size:.72rem; font-weight:700; color:{P_SUB};}}
.scard .p {{white-space:nowrap; overflow:hidden; text-overflow:ellipsis;}}
.scard .date {{font-size:.72rem; color:{P_SUB}; margin-bottom:6px;}}
.scard a.btn {{margin-top:auto; display:block; text-align:center; padding:7px 0; border-radius:8px; background:{P_PINK_D}; color:#fff !important; text-decoration:none; font-weight:700; font-size:.82rem;}}
.scard a.btn.home {{background:{P_TEXT};}}
.scard a.btn.search {{background:{P_SUB};}}
div[class*="st-key-grp_"] {{border-radius:14px; padding:10px 12px 6px; margin:8px 0;}}
div[class*="st-key-lr_"] {{border-top:2px solid #FFFFFF; padding-top:6px;}}
.lname {{font-size:.9rem; color:{P_TEXT};}}
.lsub {{font-size:.72rem; color:{P_SUB};}}
.lsub a {{color:{P_SUB};}}
.lprice {{text-align:right; font-size:.85rem; line-height:1.6;}}
div[class*="st-key-lr_"] button {{min-height:30px !important; padding:2px 6px !important; font-size:.75rem !important;}}
.card i.dot {{display:inline-block; width:10px; height:10px; border-radius:50%; margin-right:6px;}}
.demo {{background:#FFF1F3; color:{P_TEXT}; border-radius:12px; padding:8px 12px; font-size:.82rem;}}
.ai-badge {{display:inline-block; font-size:.65rem; font-weight:800; color:#fff; background:linear-gradient(90deg,#8B5CF6,#F83758); border-radius:999px; padding:1px 7px; vertical-align:2px;}}
.cal-title {{text-align:center; font-weight:800; font-size:1.05rem; color:{P_TEXT};}}
.cal {{display:grid; grid-template-columns:repeat(7, minmax(0,1fr)); gap:4px; background:{P_BOX}; border-radius:16px; padding:8px; margin:4px 0 6px;}}
.cal .w {{text-align:center; font-size:.72rem; color:{P_SUB}; padding:2px 0 4px;}}
.cal .sun {{color:{P_PINK_D} !important;}}
.cal .sat {{color:#3B82F6 !important;}}
.cal .d {{background:#fff; border-radius:10px; min-height:70px; padding:4px 3px; display:flex; flex-direction:column; gap:2px; overflow:hidden;}}
.cal .d.empty {{background:transparent;}}
.cal .d.past {{opacity:.5;}}
.cal .d.today {{box-shadow:inset 0 0 0 2px {P_PINK_D};}}
.cal .n {{font-size:.75rem; font-weight:700; color:{P_TEXT}; padding-left:2px;}}
.cal .chip {{display:block; border-radius:5px; padding:1px 3px; font-size:.6rem; line-height:1.3; color:{P_TEXT}; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;}}
.cal .more {{font-size:.6rem; color:{P_SUB}; padding-left:2px;}}
.cal .amt {{margin-top:auto; font-size:.6rem; font-weight:700; color:{P_PINK_D}; text-align:right;}}
.cal-foot {{display:flex; justify-content:space-between; font-size:.78rem; color:{P_SUB}; margin:0 2px 14px;}}
.cal-foot b {{color:{P_TEXT};}}
.row .sub {{font-size:.75rem; color:{P_SUB};}}
.pill {{display:inline-block; padding:2px 9px; border-radius:999px; font-size:.7rem; font-weight:700;}}
.pill.paid {{background:{P_LAV}; color:{P_LAV_D};}}
.pill.due {{background:{P_PINK}; color:{P_PINK_D};}}
.pill.cut {{background:{P_MINT}; color:{P_MINT_D};}}
.minus {{color:{P_MINT_D}; font-weight:700;}}
.cards {{display:grid; grid-template-columns:repeat(2, 1fr); gap:10px;}}
.ccard {{aspect-ratio:1/1; background:{P_BOX}; border-radius:16px; padding:10px;
         display:flex; flex-direction:column; justify-content:space-between; align-items:center; text-align:center;}}
.ccard .t {{font-family:'Pretendard', sans-serif !important; font-weight:800; font-size:1.3rem; color:{P_TEXT}; word-break:keep-all;}}
.ccard .why {{font-size:.8rem; color:{P_PINK_D}; font-weight:700; background:{P_PINK}; border-radius:999px; padding:2px 10px;}}
.ccard .date {{font-size:.78rem; color:{P_SUB};}}
.ccard a.btn {{display:block; width:100%; padding:8px 0; border-radius:8px; background:{P_PINK_D};
               color:#fff !important; text-decoration:none; font-weight:700; font-size:.9rem;}}
.ccard a.btn.home {{background:{P_LAV_D};}}
.ccard a.btn.search {{background:{P_SUB};}}
.upd {{background:{P_BOX}; border-radius:18px; padding:10px 12px; border-left:6px solid {P_PINK_D}; margin-bottom:8px;}}
.upd .h {{font-weight:700; font-size:.9rem;}}
.upd .s {{font-size:.75rem; color:{P_SUB};}}
div[data-testid="stButtonGroup"] button {{border-radius:999px !important; border:0 !important; background:{P_BOX} !important;}}
.st-key-gear button {{border-radius:999px !important; border:0 !important; background:{P_BOX} !important; min-height:38px;}}
.st-key-gear button[kind="primary"] {{background:{P_PINK_D} !important;}}
div[data-testid="stButtonGroup"] button[aria-checked="true"] {{background:{P_PINK_D} !important;}}
div[data-testid="stButtonGroup"] button[aria-checked="true"] * {{color:#fff !important;}}
.stButton button, .stDownloadButton button, .stLinkButton a {{border-radius:10px !important; font-weight:700; border:1.5px solid {P_LINE} !important;}}
.stButton button[kind="primary"] {{background:{P_PINK_D} !important; border-color:{P_PINK_D} !important;}}
.stButton button[kind="primary"] * {{color:#fff !important;}}
div[data-testid="stNumberInput"] input {{border-radius:16px !important;}}
div[data-testid="stExpander"] details {{border-radius:22px !important; border:0 !important; background:{P_BOX};}}
.catbar {{display:flex; height:22px; border-radius:11px; overflow:hidden; margin:4px 0 8px;}}
.legend {{display:flex; flex-wrap:wrap; gap:6px 12px; font-size:.78rem; color:{P_SUB};}}
.legend i {{display:inline-block; width:10px; height:10px; border-radius:3px; margin-right:4px; vertical-align:-1px;}}
@media (prefers-reduced-motion: reduce) {{ .catimg svg {{animation:none !important;}} }}
@media (max-width:640px) {{
  .block-container {{padding-left:.8rem; padding-right:.8rem;}}
  div[data-testid="stHorizontalBlock"] {{flex-wrap:nowrap !important; gap:8px !important;}}
  div[data-testid="stColumn"] {{min-width:0 !important; flex:1 1 0 !important; width:auto !important;}}
  div[data-testid="stButtonGroup"] > div {{flex-wrap:nowrap !important;}}
  div[data-testid="stButtonGroup"] button {{padding:4px 2px !important; min-height:34px; flex:1 1 0 !important; min-width:0 !important;}}
  div[data-testid="stButtonGroup"] button * {{font-size:.74rem !important; white-space:nowrap;}}
  /* 상단 메뉴 줄: 메뉴는 넓게, ⚙️는 작은 동그라미로 */
  div[data-testid="stHorizontalBlock"]:has(.st-key-gear) {{gap:4px !important;}}
  div[data-testid="stHorizontalBlock"]:has(.st-key-gear) > div[data-testid="stColumn"]:first-child {{flex:1 1 auto !important;}}
  div[data-testid="stHorizontalBlock"]:has(.st-key-gear) > div[data-testid="stColumn"]:last-child {{flex:0 0 38px !important; max-width:38px !important;}}
  div[data-testid="stHorizontalBlock"]:has(.st-key-gear) div[data-testid="stButtonGroup"] > div {{gap:2px !important;}}
  div[data-testid="stHorizontalBlock"]:has(.st-key-gear) div[data-testid="stButtonGroup"] button {{padding:4px 0 !important;}}
  .st-key-gear button {{padding:0 !important; min-width:38px !important; width:38px !important; min-height:34px !important;}}
  div[class*="st-key-lr_"] div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"]:first-child {{flex:2.4 1 0 !important;}}
  .scard {{height:195px; padding:10px;}}
  /* 카드 아래 버튼: 휴대폰에서는 위아래로 쌓아서 글씨가 안 잘리게 */
  div[class*="st-key-sq_"] div[data-testid="stHorizontalBlock"] {{flex-direction:column !important; gap:4px !important;}}
  div[class*="st-key-sq_"] div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"] {{width:100% !important; flex:1 1 auto !important;}}
  div[class*="st-key-sq_"] button {{min-height:32px !important; font-size:.78rem !important;}}
  .scard .t {{font-size:1rem;}}
  .ccard {{padding:8px; border-radius:20px;}}
  .ccard .t {{font-size:1.05rem;}}
  .ccard .why, .ccard .date {{font-size:.72rem;}}
  .ccard a.btn {{font-size:.78rem; padding:6px 0;}}
  .catimg {{flex-basis:80px;}}
  .tile .n {{font-size:1.1rem;}}
}}
</style>
"""

NAV = ["🏠 홈", "📝 구독", "📒 가계부", "🔔 알림"]
VIEW_MODES = ["▦ 네모", "☰ 리스트"]
SETTINGS = "⚙️ 설정"


def main():
    """Streamlit 화면 전체를 그리는 시작 함수 (상태 불러오기 → 에이전트 실행 → 탭별 화면 → 저장)"""
    import streamlit as st
    from streamlit_js_eval import streamlit_js_eval

    st.set_page_config(page_title="구독 다이어트 에이전트", page_icon="🐱", layout="centered")
    st.markdown(CSS, unsafe_allow_html=True)
    ss = st.session_state
    today = kst_today()
    cur = month_key(today)
    ss.setdefault("state", {"subs": {}, "custom": [], "history": {}})
    ss.setdefault("loaded", False)
    ss.setdefault("ver", 0)
    ss.setdefault("save_n", 0)
    ss.setdefault("nav", NAV[0])
    if ss.nav not in NAV + [None]:           # 메뉴가 바뀌기 전 값이 남아 있으면 홈으로
        ss.nav = NAV[0]
    if ss.get("view_mode") not in VIEW_MODES + [None]:
        ss.view_mode = VIEW_MODES[0]
    ss.setdefault("result", None)
    S = ss.state
    all_cats = list(CATEGORIES) + [CUSTOM_CATEGORY]

    def changed():
        """기록이 바뀌었다고 표시 → 화면 끝에서 브라우저에 저장"""
        ss.ver += 1
        ss.save_n += 1
        ss.result = None

    def sync_pills_from_state():
        """저장된 구독 목록에 맞게 분류별 선택 버튼(pills) 상태를 맞춰요"""
        for cat in all_cats:
            ss[f"pills_{cat}"] = [n for n, v in ss.state["subs"].items()
                                  if v["cat"] == cat and v.get("status", "active") == "active"]

    # ── 콜백 ──
    def go(tab):
        """다른 메뉴(탭)로 이동"""
        ss.nav = tab

    def sync_pills():
        """분류별 선택 버튼에서 고른 서비스를 구독 목록에 추가/삭제"""
        chosen = {}
        for cat in all_cats:
            for name in ss.get(f"pills_{cat}", []) or []:
                chosen[name] = cat
        S = ss.state
        for name in list(S["subs"]):
            if S["subs"][name].get("status", "active") == "active" and name not in chosen:
                del S["subs"][name]
        for name, cat in chosen.items():
            v = S["subs"].get(name)
            if v is None:
                plan, price = default_plan(name)          # 기본 요금제(스탠다드) 금액 자동 입력
                S["subs"][name] = {"cat": cat, "price": price, "plan": plan, "freq": "주 1회", "day": 1,
                                   "link": default_link(name), "status": "active"}
            elif v.get("status") == "cancelled":       # 해지했던 서비스를 다시 구독
                v["status"] = "active"
                v.pop("cancelled", None)
        changed()

    def apply_edits():
        """표에서 고친 요금·빈도·결제일을 구독 목록에 반영"""
        S = ss.state
        edits = ss.get(f"editor_{ss.ver}", {}).get("edited_rows", {})
        names = [n for n, v in S["subs"].items() if v.get("status", "active") == "active"]
        col = {"요금(원)": "price", "한 달 사용": "freq", "결제일": "day", "해지 링크": "link"}
        for i, change in edits.items():
            row = S["subs"][names[int(i)]]
            for k, v in change.items():
                if k in col and v is not None:
                    row[col[k]] = int(v) if col[k] in ("price", "day") else str(v).strip()
        changed()

    def load_sample():
        """시연용 예시 데이터 불러오기 (설정은 유지)"""
        keep = ss.state.get("settings")
        ss.state = sample_state(today)              # 예시는 화면에서만 보여 주고 저장하지 않아요
        if keep:
            ss.state["settings"] = keep
        sync_pills_from_state()
        changed()

    def clear_all():
        """구독 기록 모두 지우기 (설정은 유지)"""
        keep = ss.state.get("settings")
        ss.state = {"subs": {}, "custom": [], "history": {}}
        if keep:
            ss.state["settings"] = keep
        sync_pills_from_state()
        changed()

    def add_custom():
        """목록에 없는 서비스를 직접 추가"""
        name = ss.get("custom_name", "").strip()
        if name and name not in ss.state["custom"]:
            ss.state["custom"].append(name)
            ss[f"pills_{CUSTOM_CATEGORY}"] = (ss.get(f"pills_{CUSTOM_CATEGORY}") or []) + [name]
            sync_pills()
        ss.custom_name = ""

    def mark_cancelled(name):
        """'해지 완료' 처리 — 해지한 달을 기록하고 알뜰냥이 축하"""
        v = ss.state["subs"][name]
        v["status"], v["cancelled"] = "cancelled", cur
        ss.celebrate = {"name": name, "price": v["price"], "at": time.time(), "balloons": True}   # 알뜰냥이 칭찬해 줄 거리
        sync_pills_from_state()
        changed()

    def undo_cancel(name):
        """해지 완료를 취소하고 다시 구독 중으로"""
        v = ss.state["subs"][name]
        v["status"] = "active"
        v.pop("cancelled", None)
        sync_pills_from_state()
        changed()

    def restore_file():
        """백업한 기록 파일(.json)을 불러와 복원"""
        f = ss.get("restore_file")
        if f is not None:
            try:
                ss.state = json.loads(f.getvalue().decode("utf-8"))
                sync_pills_from_state()
                changed()
            except Exception:
                pass

    # ── 브라우저 저장소에서 지난 기록 불러오기 (처음 한 번) ──
    if not ss.loaded:
        raw = streamlit_js_eval(js_expressions=f"localStorage.getItem('{STORAGE_KEY}') || 'EMPTY'", key="ls_load")
        if raw is not None:
            ss.loaded = True
            if raw != "EMPTY" and not ss.state["subs"]:
                try:
                    ss.state = json.loads(raw)
                    sync_pills_from_state()
                except Exception:
                    pass

    # ── 구글 계정으로 로그인했다면 계정에 저장된 기록 불러오기 ──
    use_auth = auth_ready(st)
    email = None
    if use_auth and getattr(st.user, "is_logged_in", False):
        email = st.user.get("email")
    if email and ss.get("acct_loaded") != email:
        ss.acct_loaded = email
        saved = load_user_state(email)
        if saved and saved.get("subs"):
            ss.state = saved
            sync_pills_from_state()
        else:
            save_user_state(email, ss.state)       # 처음 로그인: 지금 기록을 계정에 올려 둠
        ss.acct_saved_n = ss.save_n

    S = ss.state
    S.setdefault("settings", {"sfx": True, "remind_sound": True, "remind_popup": True})
    cfg = S["settings"]
    # ── 달마다 기록 저장: 합계(history) + 그 달의 구독 내역(snaps) ──
    S.setdefault("history", {})
    snaps = S.setdefault("snaps", {})
    _before = json.dumps([S["history"], snaps], sort_keys=True, ensure_ascii=False)
    _past = sorted(m for m in set(S["history"]) | set(snaps) if m < cur)
    if _past and months_between(_past[-1], cur) <= 25:
        # 앱을 열지 않은 달은 마지막으로 기록된 달과 같았다고 보고 채워요
        _last = _past[-1]
        _m = shift_month(_last, 1)
        while _m < cur:
            S["history"].setdefault(_m, S["history"].get(_last, 0))
            if _last in snaps:
                snaps.setdefault(_m, {"subs": dict(snaps[_last]["subs"]), "cut": {}, "filled": True})
            _m = shift_month(_m, 1)
    S["history"][cur] = active_total(S)
    snaps[cur] = {
        "subs": {n: {"cat": v["cat"], "price": v["price"], "plan": v.get("plan", "")}
                 for n, v in S["subs"].items() if v.get("status", "active") == "active"},
        "cut": {n: v["price"] for n, v in S["subs"].items()
                if v.get("status") == "cancelled" and v.get("cancelled") == cur}}
    if ss.loaded and S["subs"] and json.dumps([S["history"], snaps], sort_keys=True, ensure_ascii=False) != _before:
        ss.save_n += 1                         # 새 달 기록도 브라우저에 바로 저장

    active = {n: v for n, v in S["subs"].items() if v.get("status", "active") == "active"}
    cancelled = {n: v for n, v in S["subs"].items() if v.get("status") == "cancelled"}
    this_total = active_total(S)
    last_total = S["history"].get(shift_month(cur, -1))
    diff = (last_total - this_total) if last_total is not None else None
    cum_saving = sum(v["price"] * months_between(v.get("cancelled", cur), cur) for v in cancelled.values())
    rate = round(100 * sum(v["price"] for v in cancelled.values())
                 / max(1, this_total + sum(v["price"] for v in cancelled.values())))
    subs_obj = [Subscription(n, v["cat"], v["price"], v["freq"], v["day"], v["link"]) for n, v in active.items()]
    agent = SubscriptionDietAgent()
    auto = agent.run(subs_obj) if subs_obj else None
    to_cancel = [(d, nd, dd) for d, nd, dd in (auto.upcoming if auto else []) if d.verdict == CANCEL]
    budget = int(S.get("budget") or 0)
    max_count = int(S.get("max_count") or 0)
    budget_picks, budget_after = agent.fit_budget(auto.decisions, budget, max_count) if auto else ([], this_total)
    over_money = budget > 0 and this_total > budget
    over_count = max_count > 0 and len(active) > max_count
    over = over_money or over_count

    # ── 생성형 AI 준비 (키가 없으면 AI 기능만 '준비 중'으로 보여요) ──
    @st.cache_resource(show_spinner=False)
    def _ai_client(key, preferred):
        """Gemini 클라이언트와 사용할 모델 후보를 한 번만 만들어 재사용 (재시도 대기 없이 빠르게 대체)"""
        from google import genai
        from google.genai import types as _t
        try:                                   # 붐비는 모델에서 오래 기다리지 않고 바로 다음 모델로
            client = genai.Client(api_key=key, http_options=_t.HttpOptions(
                timeout=15000, retry_options=_t.HttpRetryOptions(attempts=1)))
        except Exception:
            client = genai.Client(api_key=key)
        return client, _pick_model(client, preferred)

    @st.cache_resource(show_spinner=False)
    def _ai_total():
        """앱 전체 하루 AI 사용 횟수 (모든 사용자 공통, 무료 한도 보호용)"""
        return {"date": "", "n": 0}            # 앱 전체 하루 사용량 (모든 사용자 공통)

    _key = ai_key(st)
    ai_client = ai_model = None
    if _key:
        try:
            _pref = str(st.secrets.get("GEMINI_MODEL", "") or "")
        except Exception:
            _pref = ""
        try:
            ai_client, ai_model = _ai_client(_key, _pref)
        except Exception:
            ai_client = None
    today_s = today.isoformat()

    def ai_left():
        """이 사용자가 오늘 AI를 몇 번 더 쓸 수 있는지"""
        u = S.get("ai_use", {})
        return AI_PER_USER_DAY - (u.get("n", 0) if u.get("date") == today_s else 0)

    def ai_take():
        """AI를 한 번 쓰기 전에 남은 횟수 확인 (1인당·앱 전체)"""
        if ai_client is None:
            return False, "AI 기능은 준비 중이에요."
        tot = _ai_total()
        if tot["date"] != today_s:
            tot["date"], tot["n"] = today_s, 0
        if ai_left() <= 0:
            return False, f"오늘 AI는 {AI_PER_USER_DAY}번 다 썼어요. 내일 다시 물어봐 주세요냥 🐱"
        if tot["n"] >= AI_TOTAL_DAY:
            return False, "오늘은 알뜰냥이 너무 바빠서 쉬는 중이에요. 내일 다시 와 주세요냥 🐱"
        tot["n"] += 1
        u = S.get("ai_use", {})
        S["ai_use"] = {"date": today_s, "n": (u.get("n", 0) if u.get("date") == today_s else 0) + 1}
        ss.save_n += 1                         # 남은 횟수도 브라우저에 저장
        return True, ""

    def ai_error_text(e):
        """AI 오류를 사용자에게 보여 줄 쉬운 안내 문장으로"""
        t = str(e)
        if "429" in t or "RESOURCE_EXHAUSTED" in t or "quota" in t.lower():
            return "지금 무료 사용량이 잠깐 다 찼어요. 잠시 후 다시 해 주세요냥 🐱"
        return "알뜰냥이 잠깐 헷갈렸어요. 다시 한 번 해 주세요."

    # 분류별 고정 색 (가계부·달력이 같이 써요): 지출 큰 분류부터 차례로
    CAL_PALETTE = ["#3B82F6", "#F83758", "#8B5CF6", "#10B981", "#06B6D4", "#F472B6", "#94A3B8"]
    _ck = lambda c: c.split(" ", 1)[1] if " " in c else c
    _spend = {}
    for v in active.values():
        if v["price"]:
            _spend[_ck(v["cat"])] = _spend.get(_ck(v["cat"]), 0) + v["price"]
    _order = [k for k, _ in sorted(_spend.items(), key=lambda x: -x[1])]
    _order += [_ck(v["cat"]) for v in S["subs"].values()]
    shared_color = {k: CAL_PALETTE[i % len(CAL_PALETTE)] for i, k in enumerate(dict.fromkeys(_order))}

    # ── 상단: 제목 + 탭 ──
    ss.setdefault("show_settings", False)

    def toggle_settings():
        """⚙️ 설정 화면 열기/닫기"""
        ss.show_settings = not ss.show_settings

    def close_settings():
        """설정 화면 닫기"""
        ss.show_settings = False

    st.markdown(f'<div class="apptitle"><span class="t">💸 구독 다이어트</span>'
                f'<span class="d">{today.month}월 {today.day}일</span></div>', unsafe_allow_html=True)
    # 상단 메뉴 + 알림 옆 ⚙️ 옵션 버튼
    m1, m2 = st.columns([11, 1.4], gap="small", vertical_alignment="center")
    m1.segmented_control("메뉴", NAV, key="nav", label_visibility="collapsed", width="stretch",
                         on_change=close_settings)
    m2.button("⚙️", key="gear", on_click=toggle_settings, width="stretch",
              type="primary" if ss.show_settings else "secondary",
              help="설정 닫기" if ss.show_settings else "옵션 (소리·알림·계정)")
    tab = SETTINGS if ss.show_settings else (ss.nav or NAV[0])
    if ss.show_settings:   # 옵션을 보는 동안에는 메뉴 탭 강조를 꺼 둠
        st.markdown(f'<style>div[data-testid="stButtonGroup"] button[aria-checked="true"] {{background:{P_BOX} !important;}}'
                    f'div[data-testid="stButtonGroup"] button[aria-checked="true"] * {{color:{P_TEXT} !important;}}</style>',
                    unsafe_allow_html=True)

    # ── 예시 둘러보기 중 안내 (모든 화면 위) ──
    if S.get("sample") and not ss.show_settings:
        e1, e2 = st.columns([3, 2], vertical_alignment="center")
        e1.markdown('<div class="demo">👀 <b>예시 둘러보는 중</b> · 여기서 바꾼 내용은 저장되지 않아요</div>',
                    unsafe_allow_html=True)
        e2.button("✨ 내 구독으로 시작", key="start_real", on_click=clear_all, type="primary", width="stretch")

    # ── 알뜰냥 칭찬: 해지를 완료하면 축하해 줘요 ──
    cel = ss.get("celebrate")
    if cel and time.time() - cel["at"] > 8:          # 8초 동안만 보여 주기 (저장 때문에 화면이 다시 그려져도 유지)
        ss.celebrate = cel = None
    if cel:
        c_name, c_price = cel["name"], cel["price"]
        if cel["balloons"]:
            cel["balloons"] = False
            st.balloons()
        st.markdown(cat_says("slim", f"{c_name} 해지 성공! 잘했어요 🎉",
                             f"1년에 {c_price * 12:,}원 아꼈어요. {fun_convert(c_price * 12)}"),
                    unsafe_allow_html=True)

    # ════════════ 홈 ════════════
    if tab == NAV[0]:
        if not S["subs"]:
            st.markdown(cat_says("wave", "안녕하세요! 저는 알뜰냥이에요",
                                 "쓰고 있는 구독을 알려 주시면 줄일 곳을 찾아 드릴게요.", hero=True),
                        unsafe_allow_html=True)
            c1, c2 = st.columns(2)
            c1.button("📝 구독 등록하기", on_click=go, args=(NAV[1],), type="primary", width="stretch")
            c2.button("📋 예시로 둘러보기", on_click=load_sample, width="stretch")
        else:
            if over:
                pose = "fat"
                why = (f"예산보다 {this_total - budget:,}원 넘었어요" if over_money
                       else f"목표({max_count}개)보다 구독이 {len(active) - max_count}개 많아요")
                msg, sub = (f"헥헥… {why}",
                            f"{len(budget_picks)}개만 정리하면 목표 달성! 해지 탭에서 볼까요?")
            elif diff is not None and diff > 0:
                pose = "slim"
                msg, sub = f"지난달보다 {diff:,}원 줄였어요! 몸이 가벼워요 🎉", "이대로 계속 다이어트해 봐요."
            elif diff is not None and diff < 0:
                pose = "fat"
                msg, sub = f"헥헥… 지난달보다 {-diff:,}원 늘어서 배가 빵빵해요", "해지 탭에서 같이 다이어트해요!"
            else:
                pose = "coin"
                msg, sub = "이번 달 구독을 점검해 볼까요?", f"해지 추천이 {len(to_cancel)}개 있어요."
            st.markdown(cat_says(pose, msg, sub, hero=True), unsafe_allow_html=True)
            st.markdown(f'<div class="tip">💡 알뜰냥의 오늘의 한마디 · {CAT_TIPS[today.toordinal() % len(CAT_TIPS)]}</div>',
                        unsafe_allow_html=True)
            # ── 💬 알뜰냥에게 물어보기 (생성형 AI) ──
            st.markdown('<div class="sec">💬 알뜰냥에게 물어보기 <span class="ai-badge">AI</span></div>',
                        unsafe_allow_html=True)
            if ai_client is None:
                st.caption("AI 상담은 준비 중이에요. 곧 알뜰냥이 직접 답해 드릴게요.")
            else:
                examples = ["뭘 끊는 게 제일 좋을까?", "한 달에 3만 원 줄이려면?", "OTT를 어떻게 정리할까?"]
                ex = st.pills("예시 질문", examples, selection_mode="single", key="ask_ex", label_visibility="collapsed")
                with st.form("ask_form", border=False, clear_on_submit=False):
                    q = st.text_input("질문", value=ex or "", placeholder="예: 넷플릭스랑 티빙 중에 뭘 끊을까?",
                                      label_visibility="collapsed")
                    asked = st.form_submit_button(f"🐱 알뜰냥에게 물어보기 · 오늘 {max(ai_left(), 0)}번 남음",
                                                  type="primary", width="stretch")
                if asked and q.strip():
                    ok, why = ai_take()
                    if not ok:
                        st.warning(why)
                    else:
                        ctx = [f"이번 달 구독료 합계 {this_total:,}원, 구독 {len(active)}개"
                               + (f", 월 예산 {budget:,}원" if budget else "")
                               + (f", 목표 개수 {max_count}개" if max_count else "")]
                        for d in auto.decisions:
                            v = active.get(d.sub.name, {})
                            ctx.append(f"- {d.sub.name}({d.sub.category}): 월 {d.sub.price:,}원"
                                       f"{' ' + v.get('plan') if v.get('plan') and v.get('plan') != CUSTOM_PLAN else ''}"
                                       f", 사용 {d.sub.freq}, 결제일 {d.sub.pay_day}일, 앱 판정 {d.verdict} ({d.reason})")
                        with st.spinner("알뜰냥이 생각하는 중…"):
                            try:
                                ss.ai_answer = (q.strip(), ai_cat_advice(ai_client, ai_model, q, "\n".join(ctx)))
                            except Exception as e:
                                ss.ai_answer = None
                                st.warning(ai_error_text(e))
                if ss.get("ai_answer"):
                    aq, aa = ss.ai_answer
                    st.markdown(cat_says("wave", f"Q. {html.escape(aq)}",
                                         re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", html.escape(aa)).replace("\n", "<br>")), unsafe_allow_html=True)
                    st.caption("🤖 Google Gemini(생성형 AI)가 내 구독 정보를 바탕으로 답한 참고 의견이에요.")
            nxt = min(auto.upcoming, key=lambda x: x[2]) if auto and auto.upcoming else None
            st.markdown(f'''<div class="tiles">
              <div class="tile"><div class="l">이번 달 구독료</div><div class="n">{this_total:,}원</div></div>
              <div class="tile"><div class="l">지난달 대비</div><div class="n {'good' if (diff or 0) > 0 else ''}">
                {('-' + format(diff, ',') + '원') if diff and diff > 0 else ('+' + format(-diff, ',') + '원' if diff and diff < 0 else '변화 없음')}</div></div>
              <div class="tile"><div class="l">누적 절약액</div><div class="n blue">{cum_saving:,}원</div></div>
              <div class="tile"><div class="l">다이어트 게이지 {rate}%</div><div class="gauge"><div style="width:{min(rate,100)}%"></div></div>
                <div class="l" style="margin-top:6px">다음 결제 {(nxt[0].sub.name + ' ' + dday(nxt[2])) if nxt else '-'}</div></div>
            </div>''', unsafe_allow_html=True)
            if budget:
                used = round(100 * this_total / budget)
                bar_color = P_PINK_D if over_money else P_MINT_D
                st.markdown(
                    f'<div class="card"><h4>🎯 월 예산 {budget:,}원</h4>'
                    f'<div class="gauge"><div style="width:{min(used, 100)}%; background:{bar_color}"></div></div>'
                    f'<div style="margin-top:6px; font-size:.8rem; color:#6B7280">{used}% 사용 · '
                    + (f'<b style="color:{P_PINK_D}">{this_total - budget:,}원 초과</b>' if over_money
                       else f'{budget - this_total:,}원 여유') + '</div></div>', unsafe_allow_html=True)

            # 월별 그래프 (직접 그린 막대: 앱 디자인과 같은 톤)
            months = [shift_month(cur, -i) for i in range(5, -1, -1)]
            vals = [S["history"].get(m, 0) for m in months]
            past = [v for v in vals[:-1] if v]
            avg = round(sum(past) / len(past)) if past else 0
            top = max(vals + [budget or 0, 1])
            vs_avg = this_total - avg if avg else 0
            bars = ""
            for m, v in zip(months, vals):
                now = m == cur
                h = max(4, round(v / top * 100))
                bars += (f'<div class="mb{" now" if now else ""}">'
                         f'<div class="bar" style="height:{h}%"><span class="v">{v:,}</span></div>'
                         f'<span class="m">{"이번 달" if now else str(int(m.split("-")[1])) + "월"}</span></div>')
            lines = ""
            if budget:
                lines += f'<div class="ref bud" style="bottom:{budget / top * 100:.1f}%"><span>예산 {budget:,}</span></div>'
            badge = (f'<span class="chg {"down" if vs_avg < 0 else "up"}">평균보다 '
                     f'{abs(vs_avg):,}원 {"적게" if vs_avg < 0 else "많이"} 써요</span>') if avg and vs_avg else ""
            st.markdown(f'<div class="mchart"><div class="mc-h"><div><div class="mc-l">📊 월별 구독료</div>'
                        f'<div class="mc-n">{this_total:,}원</div>'
                        + (f'<div class="mc-leg"><i></i>예산 {budget:,}원</div>' if budget else '')
                        + f'</div>{badge}</div>'
                        f'<div class="mc-plot"><div class="mc-in">{lines}{bars}</div></div></div>', unsafe_allow_html=True)
            if to_cancel:
                st.button(f"✂️ 해지 추천 {len(to_cancel)}개 보러 가기", on_click=go, args=(NAV[1],),
                          type="primary", width="stretch")
            if S.get("sample"):
                st.caption("※ 예시 데이터의 금액과 지난 달 기록은 모두 가상입니다.")

    # ════════════ 내 구독: 등록 · 수정 · 해지를 한 페이지에서 ════════════
    elif tab == NAV[1]:
        if active:
            yearly = sum(d.sub.price for d, _, _ in to_cancel) * 12
            st.markdown(cat_says("scissors" if to_cancel else "book",
                                 f"구독 {len(active)}개 · 월 {this_total:,}원",
                                 f"해지 추천 {len(to_cancel)}개만 정리하면 1년에 {yearly:,}원 아껴요!" if to_cancel
                                 else "알뜰하게 잘 쓰고 있어요."), unsafe_allow_html=True)
        else:
            st.markdown(cat_says("book", "쓰고 있는 구독을 골라 주세요",
                                 "아래에서 서비스를 누르면 바로 등록돼요."), unsafe_allow_html=True)

        # ── ➕ 구독 추가 ──
        with st.expander("➕ 구독 추가하기", expanded=not active):
            st.caption(f"서비스를 누르면 기본 요금제(보통 스탠다드) 가격이 자동으로 들어가요. 다른 요금제는 ✏️ 수정 → 요금제 선택에서 고르면 돼요. ({PRICE_AS_OF} 참고 가격)")
            ctabs = st.tabs(all_cats)
            for t, cat in zip(ctabs, all_cats):
                with t:
                    if cat == CUSTOM_CATEGORY:
                        a, b = st.columns([3, 1])
                        a.text_input("이름", key="custom_name", placeholder="예: 리디셀렉트", label_visibility="collapsed")
                        b.button("추가", on_click=add_custom, width="stretch")
                    opts = S["custom"] if cat == CUSTOM_CATEGORY else CATEGORIES[cat]
                    if opts:
                        st.pills(cat, opts, selection_mode="multi", key=f"pills_{cat}",
                                 on_change=sync_pills, label_visibility="collapsed")
            c1, c2 = st.columns(2)
            c1.button("📋 예시 데이터", on_click=load_sample, width="stretch")
            c2.button("🗑️ 모두 지우기", on_click=clear_all, width="stretch")

        # ── 📸 AI로 한 번에 등록 (멀티모달: 캡처·결제 문자 읽기) ──
        with st.expander("📸 캡처·결제 문자로 한 번에 등록 (AI)", expanded=False):
            if ai_client is None:
                st.caption("AI 자동 등록은 준비 중이에요.")
            else:
                st.caption("카드 결제 문자나 앱스토어 '구독' 화면을 캡처해 올리거나, 문자를 붙여 넣으면 "
                           "알뜰냥(AI)이 서비스·금액·결제일을 읽어 와요. "
                           "⚠️ 카드번호·계좌번호 같은 민감한 정보는 가리고 올려 주세요.")
                up = st.file_uploader("캡처 이미지", type=["png", "jpg", "jpeg", "webp"], key="ai_img",
                                      label_visibility="collapsed")
                txt = st.text_area("결제 문자 붙여넣기", key="ai_txt", height=90,
                                   placeholder="[Web발신] 넷플릭스 13,500원 결제 (12/15) …", label_visibility="collapsed")
                if st.button(f"🐱 알뜰냥에게 읽어 달라고 하기 · 오늘 {max(ai_left(), 0)}번 남음",
                             key="ai_read", type="primary", width="stretch", disabled=not (up or txt.strip())):
                    ok, why = ai_take()
                    if not ok:
                        st.warning(why)
                    else:
                        with st.spinner("알뜰냥이 읽는 중…"):
                            try:
                                ss.ai_found = ai_read_subscriptions(
                                    ai_client, ai_model, image=up.getvalue() if up else None,
                                    mime=(up.type if up else "image/png"), text=txt or "")
                                if not ss.ai_found:
                                    st.info("구독 결제를 찾지 못했어요. 다른 캡처나 문자로 해 볼까요?")
                            except Exception as e:
                                ss.ai_found = []
                                st.warning(ai_error_text(e))
                found = ss.get("ai_found") or []
                if found:
                    st.markdown(f"**찾은 구독 {len(found)}개** · 확인하고 고친 뒤 등록하세요")
                    rows = [{"등록": True, "서비스": r["name"], "월 요금(원)": r["price"],
                             "결제일": r["pay_day"] or 1, "요금제": r["plan"] or ""} for r in found]
                    ed = st.data_editor(rows, key=f"ai_rows_{len(found)}_{ss.ver}", hide_index=True, width="stretch",
                                        num_rows="fixed", column_config={
                                            "등록": st.column_config.CheckboxColumn(width=50),
                                            "월 요금(원)": st.column_config.NumberColumn(min_value=0, step=100, format="%d"),
                                            "결제일": st.column_config.NumberColumn(min_value=1, max_value=31, step=1)})

                    def add_found(rows_now):
                        """AI가 찾은 구독 중 체크한 것을 내 구독 목록에 등록"""
                        S2 = ss.state
                        for r in rows_now:
                            if not r.get("등록") or not str(r.get("서비스") or "").strip():
                                continue
                            name = str(r["서비스"]).strip()
                            cat = next((c for c, names in CATEGORIES.items() if name in names), CUSTOM_CATEGORY)
                            if cat == CUSTOM_CATEGORY and name not in S2["custom"]:
                                S2["custom"].append(name)
                            plan = str(r.get("요금제") or "").strip()
                            S2["subs"][name] = {
                                "cat": cat, "price": int(r.get("월 요금(원)") or 0),
                                "plan": plan if plan in plan_names(name) else CUSTOM_PLAN,
                                "freq": "주 1회", "day": int(r.get("결제일") or 1),
                                "link": default_link(name), "status": "active"}
                        ss.ai_found = []
                        sync_pills_from_state()
                        changed()

                    st.button("✅ 선택한 구독 등록하기", key="ai_add", on_click=add_found, args=(ed,),
                              type="primary", width="stretch")

        if active:
            # ── 보기 모드 ──
            ss.setdefault("view_mode", VIEW_MODES[0])
            st.segmented_control("보기", VIEW_MODES, key="view_mode", label_visibility="collapsed", width="stretch")
            mode = ss.view_mode or VIEW_MODES[0]
            info = {d.sub.name: (d, nd, dd) for d, nd, dd in auto.upcoming}
            names = [d.sub.name for d in auto.decisions if d.sub.name in active]   # 해지 추천이 먼저

            def save_sub(n, sfx):
                """✏️ 수정 창에서 고른 요금제·가격·빈도·결제일·링크 저장"""
                v = ss.state["subs"][n]
                plan = ss.get(f"e_plan_{sfx}") or CUSTOM_PLAN
                typed = int(ss.get(f"e_price_{sfx}") or 0)
                if plan != CUSTOM_PLAN and plan != v.get("plan"):
                    v["price"] = plan_price(n, plan) or 0     # 요금제를 바꾸면 그 요금제 가격으로
                else:
                    v["price"] = typed                         # 같은 요금제에서 금액만 고쳤거나 직접 입력
                v["plan"] = plan
                v["freq"] = ss.get(f"e_freq_{sfx}") or v["freq"]
                v["day"] = int(ss.get(f"e_day_{sfx}") or v["day"])
                link = (ss.get(f"e_link_{sfx}") or "").strip()
                if link:
                    v["link"] = link
                changed()

            def edit_box(where, n, idx):
                """구독 하나의 ✏️ 수정 창 (요금제 선택 시 가격 자동 입력)"""
                v = active[n]
                sfx = f"{idx}_{ss.ver}"
                with where.popover("✏️ 수정", width="stretch"), st.form(f"ef_{sfx}", border=False):
                    st.markdown(f"**{n}** · [💰 공식 가격 보기]({price_link(n)})")
                    st.caption(f"⚠️ 요금제 가격은 서비스 사정에 따라 바뀔 수 있어요. {PRICE_AS_OF} 참고 가격이니 "
                               "결제 전에 💰 공식 가격 보기로 한 번 확인해 주세요.")
                    opts = plan_names(n) + [CUSTOM_PLAN]
                    cur_plan = v.get("plan") if v.get("plan") in opts else CUSTOM_PLAN
                    st.selectbox("요금제 선택", opts, index=opts.index(cur_plan), key=f"e_plan_{sfx}",
                                 help=f"요금제를 고르면 그 가격이 자동으로 들어가요. 할인 등으로 금액이 다르면 ✍️ 직접 입력을 고르고 아래에 금액을 적어 주세요. ({PRICE_AS_OF} 참고 가격)")
                    st.number_input("월 요금(원)", min_value=0, step=100, value=int(v["price"]), key=f"e_price_{sfx}")
                    st.selectbox("한 달 사용", FREQ_LABELS, index=FREQ_LABELS.index(v["freq"]) if v["freq"] in FREQ_LABELS else 0,
                                 key=f"e_freq_{sfx}")
                    st.number_input("결제일", min_value=1, max_value=31, step=1, value=int(v["day"]), key=f"e_day_{sfx}")
                    st.text_input("해지 링크", value=v["link"], key=f"e_link_{sfx}")
                    st.form_submit_button("저장", on_click=save_sub, args=(n, sfx), type="primary", width="stretch")

            def verdict_pill(d):
                """판정(유지/해지 등)을 색깔 배지 HTML로"""
                k = {CANCEL: "cut", DOWNGRADE: "down", CHECK: "chk", KEEP: "keep"}[d.verdict]
                return f'<span class="vp {k}">{d.verdict.split(" ", 1)[1]}</span>'

            if mode == VIEW_MODES[0]:
                # ▦ 네모 카드
                cols = st.columns(2)
                for i, n in enumerate(names):
                    d, nd, dd = info[n]
                    v = active[n]
                    label, kind = cancel_label(n, v["link"])
                    how = SERVICE_INFO.get(n, {}).get("how", "")
                    with cols[i % 2]:
                        with st.container(key=f"sq_{i}"):
                            st.markdown(
                                f'<div class="scard {"hot" if d.verdict == CANCEL else ""}" title="{how}">'
                                f'<div class="top">{verdict_pill(d)}<span class="cat">{v["cat"].split(" ")[0]}</span></div>'
                                f'<div class="t">{n}</div>'
                                f'<div class="p">월 {v["price"]:,}원 <span class="plan">{v.get("plan") if v.get("plan") in plan_names(n) else ""}</span></div>'
                                f'<div class="why">{d.short}</div>'
                                f'<div class="date">다음 결제 {nd.month}/{nd.day} ({dday(dd)})</div>'
                                f'<div class="date">사용 {v["freq"]}</div>'
                                f'<a class="btn {kind}" href="{v["link"]}" target="_blank">{label}</a></div>',
                                unsafe_allow_html=True)
                            b1, b2 = st.columns(2)
                            edit_box(b1, n, i)
                            b2.button("✅ 해지 완료", key=f"done_{n}", on_click=mark_cancelled, args=(n,), width="stretch")
            else:
                # ☰ 리스트 (분류별로 묶어서)
                groups = {}
                for n in sorted(names, key=lambda x: active[x]["day"]):
                    groups.setdefault(active[n]["cat"], []).append(n)
                order = list(shared_color)
                css = ""
                idx = 0
                for gi, cat in enumerate(sorted(groups, key=lambda c: order.index(_ck(c)) if _ck(c) in order else 99)):
                    g = groups[cat]
                    c = shared_color.get(_ck(cat), "#94A3B8")
                    css += f'.st-key-grp_{gi} {{background:color-mix(in srgb, {c} 13%, #ffffff);}}'
                    with st.container(key=f"grp_{gi}"):
                        st.markdown(f'<div class="csec-h"><span><i style="background:{c}"></i>{cat}'
                                    f' <span class="sub">{len(g)}개</span></span>'
                                    f'<b>{sum(active[n]["price"] for n in g):,}원</b></div>', unsafe_allow_html=True)
                        for n in g:
                            d, nd, dd = info[n]
                            v = active[n]
                            paid = min(v["day"], calendar.monthrange(today.year, today.month)[1]) <= today.day
                            with st.container(key=f"lr_{idx}"):
                                r1, r2, r3 = st.columns([5, 2, 2], vertical_alignment="center")
                                r1.markdown(f'<div class="lname">{today.month}/{v["day"]} <b>{n}</b> {verdict_pill(d)}</div>'
                                            f'<div class="lsub">{d.short} · <a href="{v["link"]}" target="_blank">해지 방법</a></div>',
                                            unsafe_allow_html=True)
                                r2.markdown(f'<div class="lprice"><b>{v["price"]:,}원</b><br>'
                                            f'<span class="pill {"paid" if paid else "due"}">{"결제 완료" if paid else "결제 예정"}</span></div>',
                                            unsafe_allow_html=True)
                                with r3:
                                    edit_box(st, n, f"l{idx}")
                                    st.button("✂️ 해지", key=f"ldone_{n}", on_click=mark_cancelled, args=(n,), width="stretch",
                                              help="해지를 마쳤으면 눌러 주세요")
                            idx += 1
                st.markdown(f"<style>{css}</style>", unsafe_allow_html=True)
            st.caption("💡 " + APP_STORE_TIP)

            # ── 🎯 다이어트 목표 ──
            st.markdown('<div class="sec">🎯 다이어트 목표</div>', unsafe_allow_html=True)
            ss.setdefault("budget_in", budget)
            ss.setdefault("count_in", max_count)

            def set_goal():
                """월 예산·목표 개수 저장"""
                ss.state["budget"] = int(ss.budget_in or 0)
                ss.state["max_count"] = int(ss.count_in or 0)
                changed()

            g1, g2 = st.columns(2)
            g1.number_input("💰 한 달 예산은 얼마까지?", min_value=0, step=5000, key="budget_in",
                            on_change=set_goal, help="0이면 제한 없음")
            g2.number_input("🔢 구독은 몇 개까지만?", min_value=0, max_value=50, step=1, key="count_in",
                            on_change=set_goal, help="0이면 제한 없음")
            goal_txt = " · ".join(t for t in [f"월 {budget:,}원" if budget else "",
                                              f"{max_count}개" if max_count else ""] if t)
            if over:
                saved = this_total - budget_after
                st.markdown(
                    f'<div class="card"><h4>✂️ 목표({goal_txt})에 맞추려면 이것만 지워요</h4>' + "".join(
                        f'<div class="row"><span><b>{d.sub.name}</b> · 월 {d.sub.price:,}원'
                        f'<br><span class="sub">{d.verdict.split(" ")[0]} {d.short}</span></span></div>'
                        for d in budget_picks)
                    + f'<div style="margin-top:8px; font-size:.85rem">정리 후 {len(active) - len(budget_picks)}개 · 월 <b>{budget_after:,}원</b> '
                      f'(월 {saved:,}원 · 1년 {saved * 12:,}원 절약)</div>'
                    + (f'<div style="font-size:.8rem; color:#6B7280">1년이면 {fun_convert(saved * 12)}만큼이에요 🎁</div>'
                       if fun_convert(saved * 12) else "") + '</div>', unsafe_allow_html=True)
            elif goal_txt:
                st.success(f"목표({goal_txt}) 달성 중이에요! 알뜰냥이 날씬해요 🐱")

            with st.expander("🧪 만약에… 이걸 끊으면? (시뮬레이터)", expanded=over):
                pick = st.multiselect("끊어 볼 구독을 골라 보세요", list(active),
                                      default=[d.sub.name for d in budget_picks if d.sub.name in active],
                                      key=f"whatif_{ss.ver}")
                cut = sum(active[n]["price"] for n in pick)
                after = this_total - cut
                fit = ((not budget) or after <= budget) and ((not max_count) or len(active) - len(pick) <= max_count)
                st.markdown(cat_says("slim" if (cut and fit) else ("fat" if not fit else "coin"),
                                     f"월 {this_total:,}원 → {after:,}원" if cut else "골라 보면 알뜰냥 몸무게가 바뀌어요",
                                     (f"1년에 {cut * 12:,}원! {fun_convert(cut * 12)}" if cut else "")
                                     + ("" if fit else " · 아직 목표보다 많아요")),
                            unsafe_allow_html=True)

            with st.expander("🧠 알뜰냥이 생각한 과정"):
                for title, msgs in auto.logs:
                    st.markdown(f"**{title}**")
                    for m in msgs:
                        st.write("· " + m)

        with st.expander("💾 기록 백업 · 불러오기"):
            st.caption("기록은 이 브라우저에 자동 저장돼요. 다른 기기로 옮길 때는 파일로 저장해 두세요.")
            st.download_button("기록 파일로 저장 (.json)", json.dumps(S, ensure_ascii=False, indent=1),
                               file_name="구독다이어트_기록.json", mime="application/json", width="stretch")
            st.file_uploader("기록 파일 불러오기", type=["json"], key="restore_file", on_change=restore_file)

    # ════════════ 가계부: 돈의 흐름만 (구독 목록은 '구독' 탭에서) ════════════
    elif tab == NAV[2]:
        cut_this = {n: v for n, v in cancelled.items() if v.get("cancelled") == cur}
        _all_m = sorted(set(S["history"]) | set(S.get("snaps", {})))
        _min_off = -(months_between(_all_m[0], cur) - 1) if _all_m and _all_m[0] < cur else 0
        ss.setdefault("led_off", 0)
        ss.led_off = max(min(ss.led_off, 0), _min_off)

        def move_led(n):
            """가계부에서 n달 앞/뒤로 이동"""
            ss.led_off = max(min(ss.led_off + n, 0), _min_off)

        vm = shift_month(cur, ss.led_off)
        vy, vmo = map(int, vm.split("-"))
        if S["subs"] and _min_off < 0:
            l1, l2, l3 = st.container(key="ledbar").columns([1, 3, 1], vertical_alignment="center")
            l1.button("◀", key="led_prev", on_click=move_led, args=(-1,), width="stretch",
                      disabled=ss.led_off <= _min_off)
            # 가운데: 누르면 달력처럼 연·월을 골라 바로 이동
            _rec = [m for m in _all_m if m <= cur] or [cur]
            _years = sorted({int(m[:4]) for m in _rec}, reverse=True)

            def pick_month(key):
                """가계부 📅 달 고르기에서 고른 연·월로 바로 이동"""
                lab = ss.get(key)
                if lab:
                    y_, m_ = ss.get("led_year", vy), int(lab.replace("월", ""))
                    ss.led_off = -(months_between(f"{y_}-{m_:02d}", cur) - 1)

            with l2.popover(f"📅 {vy}년 {vmo}월", width="stretch"):
                if len(_years) > 1:
                    if ss.get("led_year") not in _years:
                        ss.led_year = vy if vy in _years else _years[0]
                    st.segmented_control("연도", _years, key="led_year", format_func=lambda y: f"{y}년",
                                         label_visibility="collapsed")
                else:
                    ss.led_year = _years[0]
                yy = ss.led_year or vy
                _ms = [f"{int(m[5:])}월" for m in _rec if int(m[:4]) == yy]
                st.caption("기록이 있는 달만 보여요")
                _k = f"led_pick_{yy}_{vm}"
                st.pills("달 고르기", _ms, key=_k, selection_mode="single", on_change=pick_month, args=(_k,),
                         default=f"{vmo}월" if yy == vy and f"{vmo}월" in _ms else None,
                         label_visibility="collapsed")
            l3.button("▶", key="led_next", on_click=move_led, args=(1,), width="stretch",
                      disabled=ss.led_off >= 0)

        if vm == cur:
            st.markdown(cat_says("book", f"{today.month}월 구독 가계부예요",
                                 f"이번 달 {this_total:,}원 · 해지로 {sum(v['price'] for v in cut_this.values()):,}원 절약"),
                        unsafe_allow_html=True)
        if vm != cur:
            # ── 지난달 기록 보기 ──
            snap = S.get("snaps", {}).get(vm)
            tot = S["history"].get(vm, sum(v["price"] for v in (snap or {}).get("subs", {}).values()))
            prev_t = S["history"].get(shift_month(vm, -1))
            d = (tot - prev_t) if prev_t is not None else None
            st.markdown(cat_says("book", f"{vmo}월 구독 가계부예요",
                                 f"이 달 구독료 {tot:,}원"
                                 + ("" if d is None else " · 전달과 같아요" if d == 0 else
                                    f" · 전달보다 {abs(d):,}원 {'늘었어요' if d > 0 else '줄었어요'}")),
                        unsafe_allow_html=True)
            if not snap:
                st.info("이 달은 합계만 남아 있고 자세한 내역은 없어요. (이 기능이 생기기 전 기록)")
            else:
                if snap.get("filled"):
                    st.caption("이 달에는 앱을 열지 않아서, 직전 달 내역과 같다고 보고 채웠어요.")
                psubs = snap["subs"]
                by_c = {}
                for v in psubs.values():
                    if v["price"]:
                        by_c[_ck(v["cat"])] = by_c.get(_ck(v["cat"]), 0) + v["price"]
                if by_c:
                    t2 = sum(by_c.values())
                    items_p = sorted(by_c.items(), key=lambda x: -x[1])
                    col = lambda k: shared_color.get(k, CAL_PALETTE[-1])
                    segs = "".join(f'<div style="width:{v / t2 * 100:.1f}%;background:{col(k)}"></div>'
                                   for k, v in items_p)
                    rows = "".join(
                        f'<div class="row"><span><i class="dot" style="background:{col(k)}"></i>{k}'
                        f' <span class="sub">{round(v / t2 * 100)}%</span></span><b>{v:,}원</b></div>'
                        for k, v in items_p)
                    st.markdown(f'<div class="card"><h4>🧾 분류별 지출</h4><div class="catbar">{segs}</div>{rows}'
                                f'<div class="row"><b>합계</b><b>{tot:,}원</b></div></div>', unsafe_allow_html=True)
                prev_s = (S.get("snaps", {}).get(shift_month(vm, -1)) or {}).get("subs")
                rows = ""
                for n, v in sorted(psubs.items(), key=lambda x: -x[1]["price"]):
                    tag = ""
                    if prev_s is not None and n not in prev_s:
                        tag = ' <span class="vp keep">새로 시작</span>'
                    elif prev_s is not None and prev_s[n]["price"] != v["price"]:
                        tag = f' <span class="sub">(전달 {prev_s[n]["price"]:,}원)</span>'
                    pl = f' <span class="sub">{v["plan"]}</span>' if v.get("plan") and v["plan"] != CUSTOM_PLAN else ""
                    rows += f'<div class="row"><span><b>{n}</b>{pl}{tag}</span><b>{v["price"]:,}원</b></div>'
                st.markdown(f'<div class="card"><h4>📋 이 달 구독 {len(psubs)}개</h4>{rows}</div>',
                            unsafe_allow_html=True)
                if snap.get("cut"):
                    st.markdown('<div class="card"><h4>✂️ 이 달에 해지한 구독</h4>' + "".join(
                        f'<div class="row"><span><b>{n}</b></span><span class="minus">-{p:,}원/월</span></div>'
                        for n, p in snap["cut"].items()) + '</div>', unsafe_allow_html=True)
            st.button("이번 달로 돌아가기 ▶▶", key="led_now", on_click=move_led, args=(-ss.led_off,),
                      width="stretch")
        elif not S["subs"]:
            st.info("구독 탭에서 구독을 등록하면 가계부가 만들어져요.")
        else:
            # 분류별 지출
            by_cat = {}
            for v in active.values():
                if v["price"]:
                    by_cat[_ck(v["cat"])] = by_cat.get(_ck(v["cat"]), 0) + v["price"]
            if by_cat:
                tot = sum(by_cat.values())
                items_c = sorted(by_cat.items(), key=lambda x: -x[1])
                segs = "".join(f'<div style="width:{v / tot * 100:.1f}%;background:{shared_color[k]}"></div>'
                               for k, v in items_c)
                rows = "".join(
                    f'<div class="row"><span><i class="dot" style="background:{shared_color[k]}"></i>{k}'
                    f' <span class="sub">{round(v / tot * 100)}%</span></span><b>{v:,}원</b></div>' for k, v in items_c)
                st.markdown(f'<div class="card"><h4>🧾 분류별 지출</h4><div class="catbar">{segs}</div>{rows}'
                            f'<div class="row"><b>합계</b><b>{this_total:,}원</b></div></div>', unsafe_allow_html=True)
            # 해지로 아낀 돈
            if cancelled:
                st.markdown('<div class="card"><h4>✂️ 해지로 아낀 돈</h4>' + "".join(
                    f'<div class="row"><span><b>{n}</b> <span class="sub">{v.get("cancelled", "")} 해지 · '
                    f'{months_between(v.get("cancelled", cur), cur)}개월째</span></span>'
                    f'<span class="minus">-{v["price"] * months_between(v.get("cancelled", cur), cur):,}원</span></div>'
                    for n, v in cancelled.items())
                    + f'<div class="row"><b>누적 절약</b><b class="minus">{cum_saving:,}원</b></div></div>',
                    unsafe_allow_html=True)
                with st.expander("↩️ 해지 취소하기"):
                    for n in cancelled:
                        st.button(f"{n} 다시 구독 중으로 되돌리기", key=f"undo_{n}", on_click=undo_cancel, args=(n,),
                                  width="stretch")
            # 월별 기록
            hist = sorted(S["history"].items())[-12:]
            st.markdown('<div class="card"><h4>🗓️ 월별 기록 <span class="sub">· 위 ◀ 버튼으로 지난달 내역을 볼 수 있어요</span></h4>'
                        + "".join(
                f'<div class="row"><span>{m.split("-")[0][2:]}년 {int(m.split("-")[1])}월'
                f'{" (이번 달)" if m == cur else ""}</span><b>{v:,}원</b></div>' for m, v in reversed(hist))
                + '</div>', unsafe_allow_html=True)

    # ════════════ 알림 ════════════
    elif tab == NAV[3]:
        st.markdown(cat_says("alarm", "결제일 전에 제가 알려 드릴게요!",
                             "캘린더에 넣어 두면 결제 전날 오전 9시에 알림이 와요."), unsafe_allow_html=True)
        if active and auto:
            # ── 📅 결제 달력 ──
            ss.setdefault("cal_off", 0)

            def move_cal(n):
                """결제 달력을 n달 앞/뒤로 이동"""
                ss.cal_off += n

            y, m = map(int, shift_month(cur, ss.cal_off).split("-"))
            n1, n2, n3 = st.columns([1, 3, 1], vertical_alignment="center")
            n1.button("◀", key="cal_prev", on_click=move_cal, args=(-1,), width="stretch")
            n2.markdown(f'<div class="cal-title">{y}년 {m}월 결제 달력</div>', unsafe_allow_html=True)
            n3.button("▶", key="cal_next", on_click=move_cal, args=(1,), width="stretch")

            first_wd, ndays = calendar.monthrange(y, m)
            lead = (first_wd + 1) % 7                     # 일요일부터 시작
            verdict = {d.sub.name: d.verdict for d in auto.decisions}
            by_day = {}
            for name, v in active.items():
                by_day.setdefault(min(v["day"], ndays), []).append((name, v))
            cells = "".join(f'<div class="w {c}">{t}</div>' for t, c in
                            zip("일월화수목금토", ["sun", "", "", "", "", "", "sat"]))
            cells += '<div class="d empty"></div>' * lead
            month_sum = 0
            for day in range(1, ndays + 1):
                subs_d = sorted(by_day.get(day, []), key=lambda x: -x[1]["price"])
                month_sum += sum(v["price"] for _, v in subs_d)
                is_today = (y, m, day) == (today.year, today.month, today.day)
                past = (y, m) < (today.year, today.month) or ((y, m) == (today.year, today.month) and day < today.day)
                wd = (lead + day - 1) % 7
                chips = "".join(
                    f'<span class="chip" title="{n} {v["price"]:,}원" style="background:color-mix(in srgb, '
                    f'{shared_color.get(_ck(v["cat"]), "#94A3B8")} 22%, #ffffff)">'
                    f'{"✂️" if verdict.get(n) == CANCEL else ""}{n}</span>' for n, v in subs_d[:3])
                if len(subs_d) > 3:
                    chips += f'<span class="more">+{len(subs_d) - 3}</span>'
                amt = sum(v["price"] for _, v in subs_d)
                cells += (f'<div class="d{" today" if is_today else ""}{" past" if past else ""}">'
                          f'<span class="n {"sun" if wd == 0 else "sat" if wd == 6 else ""}">{day}</span>{chips}'
                          + (f'<span class="amt">{amt:,}</span>' if amt else "") + '</div>')
            st.markdown(f'<div class="cal">{cells}</div>'
                        f'<div class="cal-foot"><span>✂️ 표시는 해지 추천</span><b>이 달 결제 합계 {month_sum:,}원</b></div>',
                        unsafe_allow_html=True)

            picked = []
            st.markdown('<div class="sec">⏰ 결제 전날 리마인드</div>', unsafe_allow_html=True)
            for d, nd, dd in auto.upcoming:
                s = d.sub
                if st.checkbox(f"{d.verdict.split(' ')[0]} {s.name} · 매월 {s.pay_day}일 · 다음 {nd.month}/{nd.day} ({dday(dd)})",
                               value=d.verdict == CANCEL, key=f"rm_{s.name}"):
                    picked.append((s.name, s.price, s.pay_day, nd))
            st.download_button(f"📅 리마인드 {len(picked)}개 캘린더에 추가 (.ics)", data=make_ics(picked),
                               file_name="구독_리마인드.ics", mime="text/calendar", disabled=not picked,
                               type="primary", width="stretch")
        updates, last = load_updates()
        st.markdown('<div class="card"><h4>📣 요금·이벤트 변경 소식</h4>'
                    f'<div class="sub" style="font-size:.78rem;color:#8B909A">매일 아침 공식 가격 페이지를 자동으로 점검해요.'
                    f'{" 마지막 점검: " + last if last else ""}</div></div>', unsafe_allow_html=True)
        if updates:
            for u in updates[:10]:
                st.markdown(f'<div class="upd"><div class="h">{u.get("service","")} · {u.get("message","")}</div>'
                            f'<div class="s">{u.get("date","")} 감지 · <a href="{u.get("url","")}" target="_blank">공식 페이지 확인</a></div></div>',
                            unsafe_allow_html=True)
        else:
            st.caption("아직 감지된 변경이 없어요. 변경이 감지되면 여기에 표시돼요.")

    # ════════════ 설정 ════════════
    else:
        st.markdown(cat_says("wave", "원하는 대로 바꿔 보세요", "소리·알림·계정을 여기서 설정해요."),
                    unsafe_allow_html=True)
        st.markdown('<div class="sec">🔊 소리 · 알림</div>', unsafe_allow_html=True)

        def set_opt(k):
            """설정(효과음·알림 소리·화면 알림) 켜기/끄기 저장"""
            ss.state["settings"][k] = bool(ss[f"opt_{k}"])
            changed()

        with st.container(border=False, key="settings_box"):
            for k, label, hint in [
                ("sfx", "🔊 효과음", "메뉴는 냐옹~, 다른 버튼은 작은 톡 소리"),
                ("remind_sound", "🔔 리마인드 알림 소리", "결제 전날·당일에 딩동"),
                ("remind_popup", "💬 리마인드 화면 알림", "앱 안 알림 + 브라우저 알림"),
            ]:
                ss.setdefault(f"opt_{k}", cfg[k])
                st.toggle(label, key=f"opt_{k}", on_change=set_opt, args=(k,), help=hint)
            if cfg["remind_popup"]:
                st.button("🖥️ 브라우저 알림 허용하기", key="perm_btn", width="stretch",
                          help="한 번 허용하면 앱을 열어 둔 동안 결제 알림이 화면 구석에 떠요.")

        st.markdown('<div class="sec">💾 내 기록</div>', unsafe_allow_html=True)
        st.markdown('<div class="card"><h4>🔒 이 기기에만 저장돼요</h4><div style="font-size:.82rem;color:#8A8A8F">'
                    '등록한 구독과 기록은 지금 쓰는 이 브라우저 안에만 저장돼요. 링크를 받은 다른 사람에게는 '
                    '보이지 않고, 다른 사람의 기록도 여기에 섞이지 않아요. (예시 둘러보기는 저장되지 않아요)</div></div>',
                    unsafe_allow_html=True)
        with st.popover("🗑️ 이 기기의 내 기록 모두 지우기", width="stretch"):
            st.markdown("등록한 구독, 해지 기록, 월별 기록이 **모두 지워지고 되돌릴 수 없어요.** "
                        "필요하면 먼저 구독 페이지의 💾 기록 백업으로 파일을 저장해 두세요.")
            st.button("네, 모두 지울게요", key="wipe_all", on_click=clear_all, type="primary", width="stretch")

        st.markdown('<div class="sec">👤 계정</div>', unsafe_allow_html=True)
        if not use_auth:
            st.markdown('<div class="card"><h4>구글 로그인 준비 중</h4><div style="font-size:.82rem;color:#8A8A8F">'
                        '지금은 기록이 이 브라우저에만 저장돼요. 구글 로그인을 켜면 다른 기기에서도 '
                        '같은 기록을 볼 수 있어요. (설정 방법: 구독다이어트 폴더의 구글로그인_설정방법.txt)</div></div>',
                        unsafe_allow_html=True)
        elif email:
            st.markdown(f'<div class="card"><h4>✅ {email}</h4><div style="font-size:.82rem;color:#8A8A8F">'
                        '기록이 이 구글 계정에 자동 저장되고 있어요.</div></div>', unsafe_allow_html=True)
            st.button("로그아웃", on_click=st.logout, width="stretch")
        else:
            st.markdown('<div class="card"><h4>구글 계정으로 기록 저장</h4><div style="font-size:.82rem;color:#8A8A8F">'
                        '로그인하면 과거 기록이 계정에 저장돼서 휴대폰·PC 어디서든 이어 볼 수 있어요.</div></div>',
                        unsafe_allow_html=True)
            st.button("G  구글로 로그인", on_click=st.login, args=("google",), type="primary", width="stretch")

    # ── 결제 리마인드: 오늘·내일 결제 ──
    due = []
    for d, nd, dd in (auto.upcoming if auto else []):
        if dd <= 1:
            when = "오늘" if dd == 0 else "내일"
            due.append({"key": f"{d.sub.name}_{nd.isoformat()}",
                        "title": f"🐱 {when} {d.sub.name} 결제일이에요",
                        "body": f"{d.sub.price:,}원이 결제돼요. 계속 쓸지 확인해 보세요."})
    if due and cfg["remind_popup"] and not ss.get("toasted"):
        ss.toasted = True
        for r in due[:3]:
            st.toast(f"{r['title']} · {r['body']}", icon="🔔")

    # ── 효과음·알림 스크립트 (화면에는 안 보임) ──
    import streamlit.components.v1 as components
    components.html(SOUND_JS.replace("__CFG__", json.dumps(cfg)).replace("__DUE__", json.dumps(due, ensure_ascii=False)),
                    height=0)

    # ── 바뀐 기록을 브라우저(와 로그인한 계정)에 저장 ──
    # 예시 둘러보기 중에는 저장하지 않아요 → 내 진짜 기록이 예시로 덮이지 않음
    if ss.loaded and ss.save_n and not ss.state.get("sample"):
        payload = json.dumps(json.dumps(ss.state, ensure_ascii=False), ensure_ascii=False)
        streamlit_js_eval(js_expressions=f"localStorage.setItem('{STORAGE_KEY}', {payload}); 'saved'",
                          key=f"ls_save_{ss.save_n}")
    if email and ss.save_n != ss.get("acct_saved_n") and not ss.state.get("sample"):
        save_user_state(email, ss.state)
        ss.acct_saved_n = ss.save_n


if __name__ == "__main__":
    main()
