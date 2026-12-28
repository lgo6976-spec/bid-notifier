#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
과거 낙찰 이력(model_data.json, 포항 지역 축산 소액수의 231건 실낙찰 데이터) 기반
낙찰 확률/추천 입찰가 예측 모듈.

핵심 아이디어 (2026-09-22 학교별 최적화로 전면 개편):
- 우리는 "%"가 아니라 "원화 금액"을 확정 제출해야 하는데, 그 금액이 몇 %가
  되는지 판가름하는 예정가격은 제출 이후 15개 후보 중 4개를 뽑아 평균낸 값으로
  나중에 정해진다. 그래서 금액 환산에는 항상 "과거 평균 비율"을 쓸 수밖에 없고,
  이 평균이 실제 추첨값과 어긋나는 폭(공고 간 표준편차 약 0.7%)만큼은 어떻게
  해도 못 줄인다(연도/기초가격/품목별 패턴을 다 확인했지만 순수 무작위).
- "마진"(=학교별 목표 여유폭, 최저가 위로 몇 %p를 더 얹어 쓸지)을 예전에는
  전체 174건에 공통된 percentile 공식(SAFETY_PAD)으로 계산했는데, 이러면
  학교마다 실제 경쟁 강도가 다른 걸 못 살린다. 대신 **학교 자체 과거 기록에
  0~3.0%p 사이 여유폭을 촘촘히(0.02%p 단위) 대입해보고, 그 학교 역사에서
  실제로 무효/승/패가 어떻게 나왔을지 직접 계산**해서, "허용 무효율 상한" 안에서
  승 건수가 최대가 되는 여유폭을 학교마다 따로 찾는다(school_offset 방식).
  참여업체수 회귀보정(예전 BETA_PARTICIPANT)은 실제 설명력이 R²=1.2%로
  거의 없었던 게 확인되어 제거했다 - 이 여유폭 자체가 그 학교의 실제 참여
  구도를 이미 암묵적으로 반영한다.
- 학교 자체 이력이 등급별 MIN_RECORDS 미만이면(소표본이라 여유폭 탐색이 못
  미더우므로) 전체 풀로 대체해서 여유폭을 찾는다. 예정가격비율(mean_ratio)
  자체는 1건이라도 있으면 그 학교 값을 그대로 신뢰한다(A/B/C 세 방식 비교에서
  검증됨 - 표본이 적어도 학교 고유 신호가 있어서 전체평균보다 나음).
- 등급은 "허용 무효율 상한"으로 정의한다: 공격적(사실상 무제한, 승률만 최대화)
  / 표준(무효 20% 이내) / 보수적(무효 5% 이내) / 최대안전(무효 0%, 즉 그
  학교 역사에서 단 한 번도 무효였던 적 없는 여유폭).

※ 2026-10-14 등급별 MIN_RECORDS 분리: 192건으로 늘어난 뒤 MIN_RECORDS(자기
  학교 풀 vs 전체 풀 전환 문턱값)를 2~999까지 다시 스윕해봤더니, 등급마다
  최적값이 서로 달랐다(=단일 상수로는 동시에 최적화 불가):
    공격적   -> 14~25 구간 전체가 승률 28.6%(현 4는 26.0%)로 가장 좋음.
                이력 4~14건짜리 "애매하게 적은" 학교가 자기 데이터를 너무
                일찍 믿어서 오히려 전체 풀보다 못한 추천을 하고 있었음
                (실제로 5개 이상 학교에 걸쳐 분산된, 특정 학교 우연이 아닌
                일관된 신호로 확인 - 포항장성고/동지여자고/유성여자고/
                영일중/상도중에서 순증 +5건).
    표준/보수적/최대안전 -> 4(기존값) 대비 뚜렷한 개선 없음(승수 1건 차이
                수준, 노이즈). 그대로 4 유지.
  그래서 공격적 등급만 MIN_RECORDS=15로 올리고(14~25 구간 어디든 동일하므로
  경계값 피해서 중간값 선택), 나머지 3개 등급은 4를 유지한다. 참여업체수로
  풀을 더 세분화하는 것도 시도했으나(경쟁 많음/적음 구간을 나눠 각각 최적
  오프셋 탐색) 승률이 20.3%로 오히려 하락(표본 분할로 과적합) - 적용 안 함.

※ 2026-11-05 재검증(201건): 9~10월 낙찰 데이터가 추가된 뒤 공격적 등급
  MIN_RECORDS 7 vs 15를 leave-one-out으로 다시 비교했다.
    MR=7 : 승률 26.4%  무효율 42.3%
    MR=15: 승률 26.4%  무효율 45.8%
  승률 차이 0.0%p(2SE 약 ±6.2%p)로 동일. 무효는 일반 패찰과 같은 손해로 보므로
  (승률만 최대화가 목표) 15를 그대로 유지한다. 표준/보수적/최대안전은 7·15와
  무관하게 4 유지(결과 동일).

※ 2026-12-04 데이터 정제: 매일 자동 갱신(update_historical_data)이 키워드에
  걸린 일반/제한입찰(적격심사, 낙찰하한 84.245%, SUCBID_DCSN_MTH_CD=007) 결과까지
  model_data.json에 쌓고 있었다(215건 중 10건 - 동지여고 7, 동지고 1, 영일중 1 등).
  소액수의(최저가 낙찰, 003)와는 구조가 다른 입찰이라 _load()에서 003만 쓰도록
  걸렀다(원본 파일에는 이력으로 그대로 남김). 실제 영향 예: 동지고는 유일한 이력이
  일반입찰 1건이라 그 예정가격비율(0.9926)로 금액을 낮게 잡고 있었음.
  leave-one-out(소액수의 205건 기준) 공격적: 24.9% -> 26.3% (무효 44.9% -> 44.4%).
  차이는 노이즈 범위(±6%p)지만, 섞이면 안 되는 데이터라 바로잡음.
  같은 이유로 일반/제한입찰 공고 자체에는 예측을 붙이지 않는다(bid_notifier.py).

※ 2026-12-28 학습 데이터 정정(계산 방식은 그대로, 학습 대상만 바로잡음):
  model_data.json을 만드는 수집 코드(bid_notifier.py)에 버그가 있었다.
  (1) 유찰을 아예 기록하지 않음 -> 예정가격이 높게 나와 전원 무효가 된 건(축산
      41건, 예정가격 평균 100.83%)만 체계적으로 빠져서, 예정가격비율 평균이 실제보다
      낮게(99.78% vs 99.93%) 잡히고 무효율 검증값도 낮게 나왔다.
  (2) 낙찰자를 RNK=="1"로 찾음 -> RNK는 가격 순위가 아니라서 축산 낙찰 16건이 누락.
  (3) 제목에 품목 없는 "소액수의" 식재료 일반 입찰 15건(2026-09~12)이 섞임.
  + 2023~24년 축산 낙찰 21건은 처음부터 수집이 안 돼 있었다.
  수정 후: 축산 낙찰 231건 학습(유찰 41건은 model_data에 yuchal=true로 기록만,
  비축산은 meat=false로 남기고 학습 제외). 검증은 유찰 41건까지 포함한 272건에서,
  "우리(미보) 대신 이 금액을 냈으면 미보를 뺀 나머지 업체 중 유효 최저가보다
  낮았나"로 판정(유찰 건은 유효하기만 하면 낙찰).
  같은 272건 기준 수정 전 -> 후 (leave-one-out / 2024년 이후 190건을 그 이전
  데이터만으로 학습한 시간순 검증):
    공격적   25.7% -> 28.7%  /  30.0% -> 30.0%   (학교별 묶음 순열검정 p=0.22 / 1.00)
    표준     20.2% -> 23.2%  /  20.5% -> 20.0%   (p=0.12 / 1.00)
    보수적   19.1% -> 20.2%  /  20.0% -> 22.1%   (p=0.56 / 0.51)
    최대안전 20.6% -> 20.6%  /  22.6% -> 22.1%   (p=1.00 / 1.00)
  -> 성공률 차이는 전부 우연 범위(개선이라고 주장할 근거 없음). 추천 금액 변화는
     기초금액 대비 중앙값 0.01%p(공격적 90%가 ±0.75%p 이내). 수정 이유는 성능이
     아니라 데이터 정확성과, 아래 표시 숫자(특히 무효율)가 실제와 맞도록 하기 위함.
  같은 검토에서 시험했지만 채택하지 않은 것(전부 위와 같은 순열검정에서 유의하지 않음):
    - "추정 예정가격×최저가율"보다 낮게 쓰는 것(음수 여유폭) 허용
    - 유찰 건까지 학습해 여유폭 탐색
    - 모든 학교에 기초×최저가율×0.997 고정(경쟁사 투찰이 0.998~1.000에 몰려 있어
      그 바로 아래를 노리는 안. LOO 31.6% vs 25.7% p=0.06이지만 결과를 보고 고른 값이고,
      시간순 검증은 32.1% vs 30.0% p=0.64, 0.996/0.998이면 27%로 떨어지는 뾰족한 값)

축산 소액수의 272건(낙찰 231 + 유찰 41) leave-one-out 백테스트로 검증한 실제
성공률/무효율(2026-12-28, 위 데이터 정정 반영):
  공격적   -> 실제성공률 28.7%  (무효율 47.1%)  [MIN_RECORDS=15]
  표준     -> 실제성공률 23.2%  (무효율 18.8%)  [MIN_RECORDS=4]
  보수적   -> 실제성공률 20.2%  (무효율 14.3%)  [MIN_RECORDS=4]
  최대안전 -> 실제성공률 20.6%  (무효율 12.5%)  [MIN_RECORDS=4]
(이전 표시값 26.3/44.4, 16.6/13.2, 12.2/8.8, 11.2/6.8은 유찰이 빠진 데이터로 계산돼
 특히 안전 등급의 무효율이 실제의 절반 정도로 낮게 나와 있었다.)

※ 2026-09-22 버그 수정: _pick_offset가 승 건수가 동률인 여유폭 중 "가장 먼저
  찾은(=가장 작은)" 걸 그냥 채택하고 있었다. 포항장성고에서 발견됨 - 공격적
  등급 기준 offset=0.0과 0.94가 승 3/13으로 동률인데, 무효율은 69%대 0%로
  전혀 달랐다. 즉 무효 위험만 더 지고 승률 이득은 없는 선택을 하고 있었던
  것. 동률이면 무효율이 더 낮은 쪽을 고르도록 수정.
  (2026-10-14 재검증: 이 tie-break를 "무효 낮은 쪽" 대신 "오프셋 낮은 쪽
  (=싸게 써서 이득)"으로 바꾸면 어떨지도 검토했으나, 실제 동률 사례 3건을
  매출 기준으로 계산해보니 2곳은 현재 방식이 유리/1곳은 불리로 노이즈
  수준이라 변경하지 않음.)
※ 이전(전체 공통 percentile) 방식 대비 무효율이 크게 낮아졌다(최대안전 기준
  48.9% -> 5.7%). 승률은 등급별로 비슷하거나 소폭 낮아졌지만, 무효(자격
  미달로 아예 경쟁도 못 해보는 것)를 훨씬 많이 피할 수 있다는 게 핵심 이득.
  등급 간 승률이 100% 단조롭게 깔끔히 줄어들지 않는 것(표준<보수적 등)은
  학교마다 최적 여유폭이 들쭉날쭉하게 흩어져 있어서 생기는 leave-one-out
  특유의 잡음이다 - 절대적인 무효/승 트레이드오프 방향 자체는 일관된다.

※ 2026-09-22 추가 검토(이력 1~3건짜리 소표본 학교를 어떻게 다룰지): 이력이
  1~3건뿐인 학교(여전히 전체풀로 대체되는 경우)를 "그 학교 자체 기록만으로"
  여유폭을 찾게 하면 안 되는지도 검토했다 - 자기 자신의 1건으로 자기 자신을
  검증하면 추정오차가 0이 되어버리는 순환논리라 그 자체로는 못 쓴다. 그래서
  "전체 풀에 그 학교 자체 기록을 K번 중복해서 가중치를 주는" 절충안도
  leave-one-out으로 검증했는데(K=3/5/10/20), 개선 효과가 거의 없었고 K가
  클수록 오히려 살짝 나빠졌다(순환논리가 완전히 사라지지 않아서). 즉 이력
  1~3건 학교는 지금 갖고 있는 데이터 안에서는 "전체 풀로 대체"보다 나은
  검증된 대안이 없다 - 그 학교 자체 이력이 충분히 쌓이기 전까지는 이 한계를
  감수해야 한다.
"""
import json
import os
from statistics import mean
from collections import defaultdict

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MODEL_DATA_PATH = os.path.join(BASE_DIR, "model_data.json")

ROUND_UNIT = 100
MIN_RECORDS = 4  # 표준/보수적/최대안전 등급: 이 미만이면 여유폭 탐색은 전체 풀로 대체
MIN_RECORDS_AGGRESSIVE = 15  # 공격적 등급만: 192건 분석으로 도입, 201건 재검증(2026-11-05)에서 MR=7과 승률 동일(26.4%) → 15 유지
OFFSET_MAX = 3.0  # 여유폭 탐색 범위 상한(%p)
OFFSET_STEP = 0.02

# (label, 허용 무효율 상한, 실제성공률%, 실제무효율%, 자기학교풀 전환 MIN_RECORDS)
# - 축산 소액수의 272건(낙찰 231 + 유찰 41) leave-one-out 검증값(2026-12-28 데이터 정정 반영)
TIERS = [
    ("공격적", 1.01, 28.7, 47.1, MIN_RECORDS_AGGRESSIVE),   # 사실상 무제한 - 승률만 최대화
    ("표준", 0.20, 23.2, 18.8, MIN_RECORDS),
    ("보수적", 0.05, 20.2, 14.3, MIN_RECORDS),
    ("최대안전", 0.0, 20.6, 12.5, MIN_RECORDS),
]

_DATA = None
_BY_SCHOOL = None


def _load():
    global _DATA, _BY_SCHOOL
    if _DATA is not None:
        return
    if not os.path.exists(MODEL_DATA_PATH):
        _DATA = []
        _BY_SCHOOL = {}
        return
    with open(MODEL_DATA_PATH, encoding="utf-8") as f:
        raw = json.load(f)
    # 소액수의(최저가 낙찰, SUCBID_DCSN_MTH_CD=003)만 학습에 쓴다. 일반/제한입찰
    # (적격심사 007, 낙찰하한 84.245%)은 구조가 달라 섞으면 안 됨(2026-12-04 정제).
    # 2026-12-28: 유찰 기록(yuchal)과 축산이 아닌 입찰(meat=False)도 학습에서 뺀다.
    # 계산 방식은 그대로 두고 학습 대상만 "축산 낙찰 건"으로 바로잡은 것(아래 docstring 참고).
    _DATA = [d for d in raw
             if d.get("dcsn_mth") == "003" and not d.get("yuchal") and d.get("meat") is not False]
    by_school = defaultdict(list)
    for d in _DATA:
        by_school[d["school"]].append(d)
    _BY_SCHOOL = by_school


def _school_plnprc_ratio(recs):
    """학교 자체 예정가격비율 이력이 있으면 그대로 신뢰하고, 없으면 전체평균."""
    if not recs:
        return mean(d["plnprc_ratio"] for d in _DATA)
    return mean(d["plnprc_ratio"] for d in recs)


def _eval_offset(pool, mean_ratio, offset):
    """pool(학습 풀)에 이 여유폭을 적용했다면 각 건이 무효/승/패 중 뭐가
    됐을지 실제 금액 환산 + 그 건의 진짜 예정가격을 대입해서 센다."""
    invalid = win = 0
    n = len(pool)
    for rec in pool:
        std_pct = float(rec["std_pct"])
        best_ratio = std_pct + offset
        est_plnprc = rec["bgng_prc"] * mean_ratio
        amount = round(est_plnprc * best_ratio / 100 / ROUND_UNIT) * ROUND_UNIT
        eff = amount / rec["plnprc"] * 100
        if eff < std_pct - 1e-9:
            invalid += 1
        elif eff <= rec["win_sajeong_pct"] + 1e-9:
            win += 1
    return invalid, win, n


def _pick_offset(pool, mean_ratio, invalid_cap):
    """pool 안에서, 무효율이 invalid_cap 이하이면서 승 건수가 최대가 되는
    여유폭(%p)을 찾는다. 승 건수가 같은 여유폭이 여럿이면(흔함) 그중 무효율이
    가장 낮은 걸 고른다 - 승률 이득 없이 무효 위험만 더 지는 선택을 피하기
    위함(예: 포항장성고 공격적 등급에서 offset=0.0과 0.94가 승 3/13으로
    똑같았는데 무효율은 69%대 0%로 차이가 컸던 사례로 발견됨).
    invalid_cap을 만족하는 여유폭이 아예 없으면(극단적으로 흩어진 경우)
    무효율이 최소가 되는 여유폭으로 대체."""
    n = len(pool)
    steps = int(round(OFFSET_MAX / OFFSET_STEP)) + 1
    best_offset, best_win, best_invalid = None, -1, None
    fallback_offset, fallback_invalid, fallback_win = 0.0, n + 1, -1
    for i in range(steps):
        offset = round(i * OFFSET_STEP, 4)
        invalid, win, _ = _eval_offset(pool, mean_ratio, offset)
        # invalid_cap을 만족하는 여유폭이 하나도 없을 때 쓸 대체값: 무효율이
        # 최소인 여유폭들 중에서도(흔히 여럿 동률) 승 건수가 최대인 걸 고른다
        # (위 본 로직과 같은 이유 - 동률이면 공짜로 얻을 수 있는 승률을 버리지 않기 위함).
        if invalid < fallback_invalid or (invalid == fallback_invalid and win > fallback_win):
            fallback_invalid, fallback_offset, fallback_win = invalid, offset, win
        if n and invalid / n <= invalid_cap:
            if win > best_win or (win == best_win and invalid < best_invalid):
                best_offset, best_win, best_invalid = offset, win, invalid
    return best_offset if best_offset is not None else fallback_offset


def predict(school, bgng_prc, min_price_pct):
    """
    school: 학교명(수요기관명, PURR_NM)
    bgng_prc: 기초가격(원, int)
    min_price_pct: 공고문에 적힌 최저가(%) - 예: "예정가격의 88% 이상"이면 88.0

    반환: dict 또는 데이터가 없으면 None
    """
    _load()
    if not _DATA or not bgng_prc or not min_price_pct:
        return None

    recs = _BY_SCHOOL.get(school, [])
    # 표준/보수적/최대안전 기준(MIN_RECORDS=4)으로 대표 source/use_school/
    # n_participants를 표시한다. 공격적 등급만 아래 tier 루프에서 자체
    # MIN_RECORDS_AGGRESSIVE로 풀을 따로 고른다.
    use_school = len(recs) >= MIN_RECORDS
    pool = recs if use_school else _DATA
    source = f"{school} 자체 이력 {len(recs)}건" if use_school else f"전체 이력 {len(_DATA)}건 (해당 학교 이력 부족)"

    plnprc_ratio = _school_plnprc_ratio(recs)
    est_plnprc = round(bgng_prc * plnprc_ratio)
    n_participants = round(mean(d["n_participants"] for d in pool))

    tiers = []
    for label, invalid_cap, backtest_rate, invalid_rate, tier_min_records in TIERS:
        tier_pool = recs if len(recs) >= tier_min_records else _DATA
        offset = _pick_offset(tier_pool, plnprc_ratio, invalid_cap)
        # 최저가 미만 입찰은 법적으로 무효이므로 반드시 min_price_pct 이상으로 하한선
        best_ratio = max(min_price_pct, min_price_pct + offset)
        amount = round(est_plnprc * best_ratio / 100 / ROUND_UNIT) * ROUND_UNIT
        invalid_n, win_n, pool_n = _eval_offset(tier_pool, plnprc_ratio, offset)
        actual_prob = round(win_n / pool_n * 100) if pool_n else 0
        tiers.append({
            "label": label,
            "ratio": round(best_ratio, 2),
            "amount": amount,
            "prob": actual_prob,
            "backtest_rate": backtest_rate,
            "invalid_rate": invalid_rate,
        })

    return {
        "school": school,
        "bgng_prc": bgng_prc,
        "min_price_pct": min_price_pct,
        "est_plnprc": est_plnprc,
        "plnprc_ratio": plnprc_ratio,
        "n_participants": n_participants,
        "n_note": "학교 평균",
        "source": source,
        "use_school": use_school,
        "tiers": tiers,
    }
