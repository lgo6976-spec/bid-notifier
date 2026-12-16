#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
나라장터(조달청) 물품 입찰공고 중 축산·육류 공고 수집.

- 공공데이터포털 '조달청_나라장터 입찰공고정보서비스'(BidPublicInfoService02)의
  '나라장터검색조건에 의한 입찰공고물품조회'(getBidPblancListInfoThngPPSSrch02)를 쓴다.
  인증키는 환경변수 G2B_SERVICE_KEY 또는 config.json 의 g2b.service_key 로 받는다.
  키가 없으면 조용히 건너뛴다.
- 두 갈래로 후보를 모은다.
  1) 세부품명번호(class_codes, 기본 5011159801 '식육류') 조회: 구매대상물품 중 식육류가
     하나라도 있는 공고가 나온다(제목에 '육류'가 없어도 잡힌다).
  2) 공고명 키워드(item_keywords) 조회: 안전망. 생돼지(1010151101)·사료·축산기계처럼
     식품이 아닌 공고가 섞이므로 세부품명번호가 '50'(식품)으로 시작하는 것만 남긴다.
- API 조회기간 상한이 7일(2026-11-10 변경)이라 6일 단위 창으로 나눠 조회한다.
  · 공고게시일 기준(inqryDiv=1): 최근 lookback_days(기본 30일)를 6일씩 거슬러 조회
  · 개찰일 기준(inqryDiv=2): 지금~6일 뒤 개찰 예정인 공고 (게시일이 아무리 오래됐어도 잡힘)
  실측(2026-12, 육류 키워드 303건): 공고->마감 최대 21일, 95%가 9일 이내.
- 수요기관/공고기관명에 region_keywords(기본 "포항") 중 하나가 들어간 공고만 남긴다.
- 한 번 본 공고는 g2b_bids.json 에 저장해 두었다가 입찰마감이 지나면 지운다.
"""

import io
import json
import math
import os
import re
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATE_PATH = os.path.join(BASE_DIR, "g2b_bids.json")

API_BASE = "https://apis.data.go.kr/1230000/ad/BidPublicInfoService02/"
API_URL = API_BASE + "getBidPblancListInfoThngPPSSrch02"
KST = timezone(timedelta(hours=9))
WINDOW_DAYS = 6          # API 조회기간 상한 7일보다 살짝 작게
DEFAULT_LOOKBACK_DAYS = 30
PAGE_SIZE = 100
MAX_PAGES = 10
FOOD_CLASS_PREFIX = "50"  # 세부품명번호 50xxxxxxxx = 식품


def _now_kst():
    return datetime.now(KST).replace(tzinfo=None)


def _service_key(g2b_cfg):
    key = os.environ.get("G2B_SERVICE_KEY") or g2b_cfg.get("service_key") or ""
    key = key.strip()
    if not key or key.startswith("SET_VIA"):
        return ""
    # 공공데이터포털은 Encoding/Decoding 키 두 가지를 준다. 아래에서 urlencode 하므로
    # Encoding 키(이미 %2B 등으로 인코딩된 것)를 받았으면 한 번 풀어서 이중 인코딩을 막는다.
    if "%" in key:
        key = urllib.parse.unquote(key)
    return key


def _items_from(body):
    items = body.get("items")
    if not items:
        return []
    if isinstance(items, dict):
        items = items.get("item", [])
    if isinstance(items, dict):
        items = [items]
    return list(items)


def _call(params, timeout=30, url=API_URL):
    url = url + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        text = resp.read().decode("utf-8")
    try:
        data = json.loads(text)
    except ValueError:
        raise RuntimeError(f"JSON 아님: {text[:200]}")
    if "OpenAPI_ServiceResponse" in data:  # 게이트웨이 오류(키 미등록/트래픽 초과 등)
        hdr = data["OpenAPI_ServiceResponse"].get("cmmMsgHeader", {})
        raise RuntimeError(f"{hdr.get('errMsg')} ({hdr.get('returnAuthMsg')})")
    resp = data.get("response", {})
    header = resp.get("header", {})
    if header.get("resultCode") not in ("00", "0", None):
        raise RuntimeError(f"resultCode={header.get('resultCode')} {header.get('resultMsg')}")
    body = resp.get("body", {}) or {}
    return _items_from(body), int(body.get("totalCount") or 0)


def fetch(service_key, inqry_div, bgn, end, **filters):
    rows = []
    for page in range(1, MAX_PAGES + 1):
        params = {
            "serviceKey": service_key,
            "pageNo": page,
            "numOfRows": PAGE_SIZE,
            "type": "json",
            "inqryDiv": inqry_div,          # 1=공고게시일시, 2=개찰일시
            "inqryBgnDt": bgn.strftime("%Y%m%d%H%M"),
            "inqryEndDt": end.strftime("%Y%m%d%H%M"),
            "bidClseExcpYn": "Y",           # 입찰마감된 공고 제외
        }
        params.update(filters)
        items, total = _call(params)
        rows.extend(items)
        if len(rows) >= total or len(items) < PAGE_SIZE:
            break
        time.sleep(0.2)
    return rows


def query_windows(now, lookback_days):
    """(inqryDiv, 시작, 끝) 목록: 게시일 기준 과거 창들 + 개찰일 기준 앞으로 6일."""
    wins = []
    end = now
    while end > now - timedelta(days=lookback_days):
        bgn = end - timedelta(days=WINDOW_DAYS)
        wins.append((1, bgn, end))
        end = bgn
    wins.append((2, now, now + timedelta(days=WINDOW_DAYS)))
    return wins


def bid_key(row):
    return f"{row.get('bidNtceNo', '')}-{row.get('bidNtceOrd', '')}"


def _to_dt(s):
    """'2026-12-20 10:00:00' / '2026-12-20 10:00' / '202612201000' 등을 datetime으로."""
    s = (s or "").strip()
    digits = "".join(ch for ch in s if ch.isdigit())
    for fmt, n in (("%Y%m%d%H%M%S", 14), ("%Y%m%d%H%M", 12), ("%Y%m%d", 8)):
        if len(digits) >= n:
            try:
                return datetime.strptime(digits[:n], fmt)
            except ValueError:
                pass
    return None


def is_pohang(row, g2b_cfg):
    insts = (row.get("dminsttNm", "") or "") + " " + (row.get("ntceInsttNm", "") or "")
    return any(rk in insts for rk in g2b_cfg["region_keywords"])


def passes_item_filter(row, via_class, g2b_cfg):
    """via_class: 세부품명번호(식육류) 조회로 들어온 행이면 True."""
    nm = row.get("bidNtceNm", "")
    if any(kw in nm for kw in g2b_cfg.get("exclude_keywords", [])):
        return False
    if via_class:
        return True
    if not str(row.get("dtilPrdctClsfcNo", "")).startswith(FOOD_CLASS_PREFIX):
        return False
    return any(kw in nm for kw in g2b_cfg["item_keywords"])


def _detail_items(service_key, op, row):
    params = {"serviceKey": service_key, "pageNo": 1, "numOfRows": 50, "type": "json",
              "inqryDiv": 2,  # 2 = 입찰공고번호로 조회
              "bidNtceNo": row.get("bidNtceNo", ""), "bidNtceOrd": row.get("bidNtceOrd", "")}
    items, _ = _call(params, url=API_BASE + op)
    return items


def _pdf_text(url, max_bytes=15 * 1024 * 1024):
    try:
        import pypdf  # 선택 의존성: 없으면 공고문 파싱만 건너뛴다
    except ImportError:
        return ""
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = resp.read(max_bytes + 1)
    if len(data) > max_bytes or not data.startswith(b"%PDF"):
        return ""
    reader = pypdf.PdfReader(io.BytesIO(data))
    text = "\n".join((p.extract_text() or "") for p in reader.pages[:6])
    # 한글(HWP) -> PDF 변환본은 '계 약 기 간  :  2 0 2 7 년'처럼 글자마다 공백이 끼어 나온다.
    # 공백 비율이 높으면 두 칸 공백만 진짜 띄어쓰기로 보고 한 칸 공백은 지운다.
    if text and text.count(" ") / len(text) > 0.35:
        text = "\n".join(l.replace("  ", "\x00").replace(" ", "").replace("\x00", " ")
                         for l in text.splitlines())
    return text


_PERIOD_RE = re.compile(r"((?:계약|납품|공급|이행|구매)[^\n:：]{0,6}기간)\s*[:：]\s*([^\n]+)")


def _parse_notice(text):
    out = {}
    for m in _PERIOD_RE.finditer(text):
        val = m.group(2).strip()
        if re.search(r"20\d\d|개월", val):
            out["period"] = f"{m.group(1)}: {val}"[:90]
            break
    if re.search(r"단가\s*총액|단가의\s*합계", text):
        out["unit_total"] = True
    return out


def _notice_pdf_url(row):
    pdfs = []
    for i in range(1, 11):
        nm, url = row.get(f"ntceSpecFileNm{i}", ""), row.get(f"ntceSpecDocUrl{i}", "")
        if url and nm.lower().endswith(".pdf"):
            pdfs.append((0 if "공고" in nm else 1, i, url))
    return min(pdfs)[2] if pdfs else ""


def fetch_detail(service_key, row, cached, log):
    """매칭된 공고 1건의 상세(기초금액/예비가격범위, 납품기한/장소/품목, 참가가능지역,
    면허제한, 공고문 PDF의 계약기간)를 모은다. 실패한 항목은 건너뛴다.
    기초금액은 공고 뒤에 공개되기도 하므로 API 항목은 매번 다시 받고,
    PDF 파싱 결과만 캐시한다."""
    d = dict(cached or {})
    label = bid_key(row)
    try:
        it = _detail_items(service_key, "getBidPblancListInfoThngBsisAmount02", row)
        if it and it[0].get("bssamt"):
            d["bssamt"] = it[0]["bssamt"]
            d["rng"] = [it[0].get("rsrvtnPrceRngBgnRate", ""), it[0].get("rsrvtnPrceRngEndRate", "")]
    except Exception as e:
        log(f"  WARNING: [나라장터] {label} 기초금액 조회 실패: {e}")
    try:
        its = _detail_items(service_key, "getBidPblancListInfoThngPurchsObjPrdct02", row)
        if its:
            d["dlvr_tmlmt"] = max((x.get("dlvrTmlmtDt") or "") for x in its)[:10]
            d["dlvr_plce"] = its[0].get("dlvrPlce", "")
            d["items"] = ", ".join(x.get("prdctSpecNm", "") for x in its if x.get("prdctSpecNm"))[:120]
    except Exception as e:
        log(f"  WARNING: [나라장터] {label} 구매물품 조회 실패: {e}")
    try:
        its = _detail_items(service_key, "getBidPblancListInfoPrtcptPsblRgn02", row)
        d["rgns"] = sorted({x.get("prtcptPsblRgnNm", "") for x in its if x.get("prtcptPsblRgnNm")})
    except Exception as e:
        log(f"  WARNING: [나라장터] {label} 참가가능지역 조회 실패: {e}")
    try:
        its = _detail_items(service_key, "getBidPblancListInfoLicenseLimit02", row)
        groups = {}
        for x in its:  # 같은 그룹 = 모두 필요(AND), 다른 그룹 = 그중 하나(OR)
            groups.setdefault(x.get("lmtGrpNo", ""), []).append(x.get("lcnsLmtNm", ""))
        d["licenses"] = " 또는 ".join(" + ".join(v) for _, v in sorted(groups.items()))
    except Exception as e:
        log(f"  WARNING: [나라장터] {label} 면허제한 조회 실패: {e}")
    if "notice_parsed" not in d:
        url = _notice_pdf_url(row)
        if url:
            try:
                d.update(_parse_notice(_pdf_text(url)))
                d["notice_parsed"] = True
            except Exception as e:
                log(f"  WARNING: [나라장터] {label} 공고문 PDF 파싱 실패: {e}")
    return d


def load_state():
    if not os.path.exists(STATE_PATH):
        return {}
    with open(STATE_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def save_state(state):
    with open(STATE_PATH, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def collect(config, log):
    """나라장터 공고를 수집해 [(row, is_new), ...](신규 먼저, 그다음 마감순)를 돌려준다.
    키가 없거나 g2b.enabled=false면 None(= 이 기능 꺼짐)을 돌려준다.
    API 오류는 조회 단위로 삼켜서 한 건 실패가 전체를 막지 않게 한다."""
    g2b_cfg = config.get("g2b") or {}
    if not g2b_cfg.get("enabled", True):
        return None
    service_key = _service_key(g2b_cfg)
    if not service_key:
        log("[나라장터] 인증키(G2B_SERVICE_KEY) 없음 -> 건너뜀")
        return None

    now = _now_kst()
    lookback = int(g2b_cfg.get("lookback_days", DEFAULT_LOOKBACK_DAYS))
    queries = [("dtilPrdctClsfcNo", c, True) for c in g2b_cfg.get("class_codes", [])]
    queries += [("bidNtceNm", kw, False) for kw in g2b_cfg["item_keywords"]]

    fetched = {}
    n_calls = n_err = n_raw = 0
    for inqry_div, bgn, end in query_windows(now, lookback):
        for param, value, via_class in queries:
            n_calls += 1
            try:
                rows = fetch(service_key, inqry_div, bgn, end, **{param: value})
            except Exception as e:
                n_err += 1
                log(f"  WARNING: [나라장터] {param}={value} inqryDiv={inqry_div} "
                    f"{bgn:%m/%d}~{end:%m/%d} 조회 실패: {e}")
                continue
            n_raw += len(rows)
            for row in rows:
                if passes_item_filter(row, via_class, g2b_cfg) and is_pohang(row, g2b_cfg):
                    fetched[bid_key(row)] = row
            time.sleep(0.2)
    log(f"  [나라장터] 조회 {n_calls}회(실패 {n_err}) · 전국 후보 {n_raw}건 · 포항 축산 {len(fetched)}건")

    def is_open(row):
        clse = _to_dt(row.get("bidClseDt"))
        return clse is None or clse >= now

    state = load_state()
    today = now.strftime("%Y-%m-%d")
    new_keys = set()
    for k, row in fetched.items():
        if not is_open(row):
            continue
        if k not in state:
            new_keys.add(k)
            state[k] = {"first_seen": today, "row": row}
        else:
            state[k]["row"] = row  # 정정공고 등으로 바뀐 값 반영

    # 입찰마감이 지난 공고는 상태에서 제거
    open_state = {k: v for k, v in state.items() if is_open(v["row"])}
    for v in open_state.values():
        v["detail"] = fetch_detail(service_key, v["row"], v.get("detail"), log)
    if n_err < n_calls:  # 전부 실패한 날엔 상태를 덮어쓰지 않는다
        save_state(open_state)

    result = []
    for k, v in open_state.items():
        row = dict(v["row"])
        row["_detail"] = v.get("detail", {})
        result.append((row, k in new_keys))
    result.sort(key=lambda t: (not t[1], t[0].get("bidClseDt", "")))
    log(f"[나라장터] 포항 축산·육류 진행중 {len(result)}건 (신규 {len(new_keys)}건)")
    return result


def _won(s):
    try:
        n = int(float(str(s).strip()))
    except (ValueError, TypeError):
        return "-"
    return f"{n:,}원" if n > 0 else "-"


def _dday(s):
    d = _to_dt(s)
    if not d:
        return ""
    days = (d.date() - _now_kst().date()).days
    return "D-DAY" if days == 0 else (f"D-{days}" if days > 0 else f"D+{-days}")


def floor_amounts(bssamt, rng, lwlt_rate):
    """낙찰하한 금액 = 예정가격 x 낙찰하한율. 예정가격은 기초금액의 rng(예: -3~+3%) 안에서
    정해지므로, 그 양 끝과 가운데(100%)일 때의 하한 금액을 돌려준다(원 미만 올림).
    예측이 아니라 공고 조건만으로 하는 산수다."""
    try:
        b = float(bssamt)
        rate = float(lwlt_rate)
        lo, hi = float(rng[0]), float(rng[1])
    except (TypeError, ValueError, IndexError):
        return None
    if b <= 0 or rate <= 0:
        return None
    return [(100 + p, math.ceil(b * (100 + p) / 100 * rate / 100)) for p in (lo, 0.0, hi)]


def format_email_section(items):
    if not items:
        return ""
    new_count = sum(1 for _, is_new in items if is_new)
    lines = [f"■■■ 나라장터 축산·육류 공고: 신규 {new_count}건 (진행중 전체 {len(items)}건) ■■■\n"]
    for r, is_new in items:
        d = r.get("_detail") or {}
        flag = "[신규] " if is_new else "[기존] "
        dminstt = r.get("dminsttNm", "")
        ntceinstt = r.get("ntceInsttNm", "")
        out = [f"■ {flag}{r.get('bidNtceNm', '')}",
               f"   수요기관: {dminstt}" + (f" (공고기관: {ntceinstt})" if ntceinstt and ntceinstt != dminstt else ""),
               f"   공고번호: {bid_key(r)}"]
        if d.get("items") or r.get("prdctSpecNm"):
            out.append(f"   품목: {d.get('items') or r.get('prdctSpecNm')}")
        if d.get("period"):
            out.append(f"   {d['period']}  (공고문)")
        if d.get("dlvr_tmlmt"):
            out.append(f"   납품기한: {d['dlvr_tmlmt']}")
        if d.get("dlvr_plce"):
            out.append(f"   납품장소: {d['dlvr_plce']}")
        out.append(f"   입찰마감: {r.get('bidClseDt', '')} ({_dday(r.get('bidClseDt'))}) · 개찰: {r.get('opengDt', '')}")

        method = " / ".join(x for x in (r.get("cntrctCnclsMthdNm", ""), r.get("sucsfbidMthdNm", "")) if x)
        if method:
            out.append(f"   계약/낙찰방법: {method}")
        out.append(f"   추정가격: {_won(r.get('presmptPrce'))} · 배정예산: {_won(r.get('asignBdgtAmt'))}")
        if d.get("bssamt"):
            rng = d.get("rng") or ["", ""]
            prdprc = (f"{r.get('totPrdprcNum')}개 중 {r.get('drwtPrdprcNum')}개 추첨 평균"
                      if r.get("totPrdprcNum") else "")
            out.append(f"   기초금액: {_won(d['bssamt'])} (예비가격 {rng[0]}%~{rng[1]}%"
                       + (f", {prdprc}" if prdprc else "") + ")"
                       + ("  ※ 단가총액입찰: 투찰금액 = 단가 합계" if d.get("unit_total") else ""))
        else:
            out.append("   기초금액: 아직 미공개")
        lw = r.get("sucsfbidLwltRate")
        if lw:
            out.append(f"   낙찰하한율: {lw}%")
            fa = floor_amounts(d.get("bssamt"), d.get("rng"), lw)
            if fa:
                out.append("   하한 금액(산수): " + " / ".join(f"예정가격 {p:g}%면 {a:,}원" for p, a in fa))
                out.append("     → 투찰금액이 그날 예정가격 x 하한율보다 낮으면 낙찰 대상에서 빠짐."
                           f" {fa[-1][1]:,}원 이상이면 항상 하한 이상, {fa[0][1]:,}원 미만이면 항상 미달."
                           " (추천가 아님)")
        qual = []
        if d.get("rgns"):
            qual.append("지역 " + ", ".join(d["rgns"]))
        if d.get("licenses"):
            qual.append("면허 " + d["licenses"])
        if qual:
            out.append("   참가자격: " + " · ".join(qual))
        if r.get("ntceInsttOfclNm"):
            out.append(f"   담당자: {r.get('ntceInsttOfclNm')} {r.get('ntceInsttOfclTelNo', '')}")
        pdf = _notice_pdf_url(r)
        if pdf:
            out.append(f"   공고문(PDF): {pdf}")
        if r.get("bidNtceDtlUrl"):
            out.append(f"   상세: {r.get('bidNtceDtlUrl')}")
        lines.append("\n".join(out) + "\n")
    return "\n".join(lines) + "\n"
