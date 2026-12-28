#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
공공급식통합플랫폼(NeaT, ns.eat.co.kr) 입찰공고 알리미

- 로그인 없이 조회 가능한 내부 API(selectTmBidMBidPbancList.do)를 호출해
  전국 학교급식 입찰공고 목록을 가져온다.
- config.json 의 지역/품목 키워드로 필터링한다.
- 새로 발견된 공고가 있으면 이메일로 알린다 (전체 목록 + 신규 표시, seen_ids.json 으로 중복 방지).
- 현재 조건에 맞는 전체 공고를 dashboard.html(또는 DASHBOARD_FILENAME) 로 생성한다.
"""

import json
import os
import re
import smtplib
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from email.mime.text import MIMEText
from email.header import Header
from xml.etree import ElementTree as ET

import predictor
import competitors
import g2b

_BAD_AMP_RE = re.compile(r"&(?!#\d+;|#x[0-9A-Fa-f]+;|amp;|lt;|gt;|apos;|quot;)")
_BAD_CTRL_RE = re.compile(r"[\x00-\x08\x0B\x0C\x0E-\x1F]")


def sanitize_xml(text):
    """서버 응답에 이스케이프되지 않은 '&'나 XML 금지 제어문자가 섞여 오는 경우가 있어 보정한다."""
    text = _BAD_AMP_RE.sub("&amp;", text)
    text = _BAD_CTRL_RE.sub("", text)
    return text

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(BASE_DIR, "config.json")
SEEN_PATH = os.path.join(BASE_DIR, "seen_ids.json")
DASHBOARD_PATH = os.path.join(BASE_DIR, os.environ.get("DASHBOARD_FILENAME", "dashboard.html"))
LOG_PATH = os.path.join(BASE_DIR, "run.log")
SITE_DIR = os.path.join(BASE_DIR, "site")
SITE_INDEX_PATH = os.path.join(SITE_DIR, "index.html")
MODEL_DATA_PATH = os.path.join(BASE_DIR, "model_data.json")
COMPANY_STATS_PATH = os.path.join(BASE_DIR, "company_stats.json")
PENDING_OUTCOMES_PATH = os.path.join(BASE_DIR, "pending_outcomes.json")

API_URL = "https://ns.eat.co.kr/nm/ep/600/selectTmBidMBidPbancList.do"
REFERER = "https://ns.eat.co.kr/NeaT/eats/index.html"
NS = "http://www.nexacroplatform.com/platform/dataset"

REQUEST_TEMPLATE = """<?xml version="1.0" encoding="UTF-8"?>
<Root xmlns="{ns}">
\t<Parameters />
\t<Dataset id="ds_searchParam">
\t\t<ColumnInfo>
\t\t\t<Column id="P_BID_NM" type="STRING" size="256" />
\t\t\t<Column id="P_ELCTRN_BID_NO" type="STRING" size="256" />
\t\t\t<Column id="P_BID_BGNG_DT" type="STRING" size="256" />
\t\t\t<Column id="P_BID_END_DT" type="STRING" size="256" />
\t\t\t<Column id="P_PRGRS_STAT_CD" type="STRING" size="256" />
\t\t\t<Column id="P_INST_NM" type="STRING" size="256" />
\t\t\t<Column id="P_CTPV_CD" type="STRING" size="256" />
\t\t\t<Column id="P_SGG_CD" type="STRING" size="256" />
\t\t\t<Column id="P_SRTNG_SEQN" type="STRING" size="256" />
\t\t\t<Column id="P_DNTT_CNPT_CD" type="STRING" size="256" />
\t\t\t<Column id="P_INST_GB_CD" type="STRING" size="256" />
\t\t\t<Column id="EXCEL_GB_CD" type="STRING" size="256" />
\t\t\t<Column id="JSP_YN" type="STRING" size="256" />
\t\t</ColumnInfo>
\t\t<Rows>
\t\t\t<Row>
\t\t\t\t<Col id="P_PRGRS_STAT_CD">{status}</Col>
\t\t\t\t<Col id="P_CTPV_CD">{ctpv_cd}</Col>
\t\t\t\t<Col id="P_SGG_CD">{sgg_cd}</Col>
\t\t\t</Row>
\t\t</Rows>
\t</Dataset>
\t<Dataset id="_ds_pagingInfo">
\t\t<ColumnInfo>
\t\t\t<Column id="START_PAGE" type="STRING" size="255" />
\t\t\t<Column id="PAGE_SIZE" type="STRING" size="255" />
\t\t</ColumnInfo>
\t\t<Rows>
\t\t\t<Row>
\t\t\t\t<Col id="START_PAGE">{page}</Col>
\t\t\t\t<Col id="PAGE_SIZE">{page_size}</Col>
\t\t\t</Row>
\t\t</Rows>
\t</Dataset>
\t<Dataset id="_ds_tranInfo">
\t\t<ColumnInfo>
\t\t\t<Column id="STM_ID" type="STRING" size="255" />
\t\t\t<Column id="MENU_ID" type="STRING" size="255" />
\t\t\t<Column id="MENU_NO" type="STRING" size="255" />
\t\t\t<Column id="PRGRM_ID" type="STRING" size="255" />
\t\t\t<Column id="PRGRM_URL" type="STRING" size="255" />
\t\t\t<Column id="POPUP_YN" type="STRING" size="255" />
\t\t\t<Column id="OPERSYSM_NM" type="STRING" size="255" />
\t\t\t<Column id="WBSR_VER_VL" type="STRING" size="255" />
\t\t\t<Column id="LG_MNG_YN" type="STRING" size="255" />
\t\t\t<Column id="NEXA_CNPT" type="STRING" size="255" />
\t\t</ColumnInfo>
\t\t<Rows>
\t\t\t<Row>
\t\t\t\t<Col id="STM_ID">NEAT</Col>
\t\t\t\t<Col id="MENU_ID">80013</Col>
\t\t\t\t<Col id="MENU_NO">8060100</Col>
\t\t\t\t<Col id="PRGRM_ID">EPTM600M01</Col>
\t\t\t\t<Col id="PRGRM_URL">ep_tm</Col>
\t\t\t\t<Col id="POPUP_YN">N</Col>
\t\t\t\t<Col id="OPERSYSM_NM">Windows 10 64bit</Col>
\t\t\t\t<Col id="WBSR_VER_VL">Chrome 120.0</Col>
\t\t\t\t<Col id="NEXA_CNPT" />
\t\t\t</Row>
\t\t</Rows>
\t</Dataset>
</Root>
"""

DETAIL_API_URL = "https://ns.eat.co.kr/nm/ep/600/selectBidDtl.do"

DETAIL_REQUEST_TEMPLATE = """<?xml version="1.0" encoding="UTF-8"?>
<Root xmlns="{ns}">
\t<Parameters />
\t<Dataset id="ds_searchParam">
\t\t<ColumnInfo>
\t\t\t<Column id="ELCTRN_BID_ID" type="STRING" size="256" />
\t\t\t<Column id="ACT_TYPE" type="STRING" size="256" />
\t\t\t<Column id="SUCBID_RSN" type="STRING" size="256" />
\t\t</ColumnInfo>
\t\t<Rows>
\t\t\t<Row>
\t\t\t\t<Col id="ELCTRN_BID_ID">{bid_id}</Col>
\t\t\t\t<Col id="ACT_TYPE">S</Col>
\t\t\t</Row>
\t\t</Rows>
\t</Dataset>
\t<Dataset id="_ds_tranInfo">
\t\t<ColumnInfo>
\t\t\t<Column id="STM_ID" type="STRING" size="255" />
\t\t</ColumnInfo>
\t\t<Rows>
\t\t\t<Row>
\t\t\t\t<Col id="STM_ID">NEAT</Col>
\t\t\t</Row>
\t\t</Rows>
\t</Dataset>
</Root>
"""

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/120.0 Safari/537.36",
    "Content-Type": "text/xml",
    "Accept": "application/xml, text/xml, */*",
    "X-Requested-With": "XMLHttpRequest",
    "Referer": REFERER,
}


def log(msg):
    line = f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}"
    print(line)
    with open(LOG_PATH, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def load_config():
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        config = json.load(f)

    # GitHub Actions 등 CI 환경에서는 비밀번호를 config.json이 아니라
    # 환경변수(= GitHub Secrets)로 주입한다. 있으면 우선 사용.
    if os.environ.get("SMTP_USER"):
        config["smtp"]["user"] = os.environ["SMTP_USER"]
    if os.environ.get("SMTP_APP_PASSWORD"):
        config["smtp"]["app_password"] = os.environ["SMTP_APP_PASSWORD"]
    if os.environ.get("RECIPIENT_EMAIL"):
        config["recipient_email"] = os.environ["RECIPIENT_EMAIL"]

    return config


def load_seen():
    if not os.path.exists(SEEN_PATH):
        return {}
    with open(SEEN_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def save_seen(seen):
    with open(SEEN_PATH, "w", encoding="utf-8") as f:
        json.dump(seen, f, ensure_ascii=False, indent=2)


def http_post(url, body, timeout=60):
    req = urllib.request.Request(url, data=body.encode("utf-8"), headers=HEADERS, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8")


def fetch_page(status, ctpv_cd, sgg_cd, page, page_size):
    body = REQUEST_TEMPLATE.format(ns=NS, status=status, ctpv_cd=ctpv_cd, sgg_cd=sgg_cd, page=page, page_size=page_size)
    text = http_post(API_URL, body, timeout=60)
    root = ET.fromstring(sanitize_xml(text))
    err = root.find(f"{{{NS}}}Parameters/{{{NS}}}Parameter[@id='ErrorCode']")
    if err is not None and err.text and err.text.strip() not in ("0",):
        msg_el = root.find(f"{{{NS}}}Parameters/{{{NS}}}Parameter[@id='ErrorMsg']")
        raise RuntimeError(f"API ErrorCode={err.text} msg={msg_el.text if msg_el is not None else ''}")

    rows = []
    ds = root.find(f"{{{NS}}}Dataset[@id='ds_list']")
    if ds is None:
        return rows
    for row in ds.findall(f"{{{NS}}}Rows/{{{NS}}}Row"):
        d = {}
        for col in row.findall(f"{{{NS}}}Col"):
            d[col.get("id")] = (col.text or "").strip()
        rows.append(d)
    return rows


def fetch_all_bids(status, ctpv_cd, sgg_cd, page_size):
    """P_CTPV_CD/P_SGG_CD로 서버 단에서 이미 해당 시/군 소재 기관으로 걸러서 받아온다
    (전국 데이터를 받아 클라이언트에서 지역 문자열로 거르지 않는다).
    결과가 ETN_BID_ID 내림차순(최신순)으로 오는 것을 이용해, 한 페이지 전체가 이미
    마감된(BID_END_DT < 지금) 공고뿐이면 그 뒤로는 더 오래된 데이터만 나온다고 보고
    조기 종료한다."""
    all_rows = []
    page = 1
    now_str = datetime.now().strftime("%Y%m%d%H%M%S%f")[:17]
    while True:
        rows = fetch_page(status, ctpv_cd, sgg_cd, page, page_size)
        all_rows.extend(rows)
        log(f"  page {page}: {len(rows)}건 (누적 {len(all_rows)}건)")

        if rows and all(r.get("BID_END_DT", "") < now_str for r in rows):
            log("  페이지 전체가 이미 마감된 공고 -> 조기 종료")
            break
        if len(rows) < page_size:
            break
        page += 1
        if page > 80:  # safety cap
            log("WARNING: page cap reached (80 pages), stopping pagination")
            break
    return all_rows


def fetch_bid_detail(bid_id):
    """공고 상세(기초가격/공고게시일/입찰기간/개찰일시/자격조건 등)를 가져온다.
    실패해도 목록 알림 자체는 계속 진행할 수 있도록 예외를 삼키고 빈 dict를 돌려준다."""
    body = DETAIL_REQUEST_TEMPLATE.format(ns=NS, bid_id=bid_id)
    try:
        text = http_post(DETAIL_API_URL, body, timeout=30)
        root = ET.fromstring(sanitize_xml(text))
    except Exception as e:
        log(f"  WARNING: 상세정보 조회 실패 (ETN_BID_ID={bid_id}): {e}")
        return {}

    ds = root.find(f"{{{NS}}}Dataset[@id='ds_info']")
    if ds is None:
        return {}
    row = ds.find(f"{{{NS}}}Rows/{{{NS}}}Row")
    if row is None:
        return {}
    d = {}
    for col in row.findall(f"{{{NS}}}Col"):
        d[col.get("id")] = (col.text or "").strip()
    return d


def fetch_bid_outcome(bid_id):
    """개찰 결과 수집용: ds_info + ds_bidList(전체 참가업체 사정률)를 한 번에 조회한다.
    낙찰이면 {"status": "낙찰", info, participants, winner},
    유찰이면 {"status": "유찰", info, participants(보통 비어 있음), winner: None}.
    아직 결과 전(취소/진행중)이거나 조회 실패면 None.

    ※ 2026-12-28 수정 두 가지:
    - 낙찰자는 BID_STT_NM == "낙찰"로 찾는다. 예전엔 RNK == "1"도 요구했는데, RNK는
      가격 순위가 아니라서(예: 5210446은 낙찰자가 RNK 5) 낙찰자가 RNK 1이 아닌 건
      (2023년 이후 키워드 매칭 낙찰 53건, 그중 축산 16건)이 통째로 버려지고 있었다.
    - 유찰(전원 최저가 미달 등)도 예정가격은 확정되므로 기록한다. 예전엔 버려서, 예정가격이
      높게 나온 건만 체계적으로 빠지는 편향이 있었다(축산 유찰 41건, 예정가격 평균 100.83%)."""
    body = DETAIL_REQUEST_TEMPLATE.format(ns=NS, bid_id=bid_id)
    try:
        text = http_post(DETAIL_API_URL, body, timeout=30)
        root = ET.fromstring(sanitize_xml(text))
    except Exception as e:
        log(f"  WARNING: 개찰결과 조회 실패 (ETN_BID_ID={bid_id}): {e}")
        return None

    info_ds = root.find(f"{{{NS}}}Dataset[@id='ds_info']")
    info_row = info_ds.find(f"{{{NS}}}Rows/{{{NS}}}Row") if info_ds is not None else None
    if info_row is None:
        return None
    info = {}
    for col in info_row.findall(f"{{{NS}}}Col"):
        info[col.get("id")] = (col.text or "").strip()

    status = info.get("ELCTRN_BID_STT_NM")
    if status not in ("낙찰", "유찰"):
        return None  # 아직 결과 확정 전(진행중/취소 등)

    bidlist_ds = root.find(f"{{{NS}}}Dataset[@id='ds_bidList']")
    participants = []
    winner = None
    if bidlist_ds is not None:
        for row_el in bidlist_ds.findall(f"{{{NS}}}Rows/{{{NS}}}Row"):
            row = {}
            for col in row_el.findall(f"{{{NS}}}Col"):
                row[col.get("id")] = (col.text or "").strip()
            participants.append(row)
            if row.get("BID_STT_NM") == "낙찰":
                winner = row

    if status == "낙찰" and not winner:
        return None
    return {"status": status, "info": info, "participants": participants, "winner": winner}


# 축산 입찰 판정용. "OO학교 소액수의"처럼 제목에 품목이 없는 공고는 식재료 일반(채소/공산품)
# 입찰일 수도 있어서, 제목에 축산 품목이 있거나 축산 전문업체가 참가한 건만 축산으로 본다
# (2026-12-28: 9~12월 식재료 일반 입찰 15건이 학습 데이터에 섞여 있던 것을 발견).
# 2023년 이후 낙찰 371건에서 "제목에 축산 품목" 건은 전부 이 3사 중 한 곳 이상이 참가했다.
MEAT_SPECIALISTS = {"장기농장 미보축산", "태화축산", "신포항축산 영농조합법인"}
MEAT_TITLE_KEYWORDS = ["고기", "축산", "돼지", "육류", "한우", "축산물", "우돈"]


def _shipper_name(row):
    return (row.get("SHIPPER_NM") or "").replace("\xa0", " ").strip()


def is_meat_bid(bid_nm, participants):
    """축산 입찰이면 True, 아니면 False. 참가업체가 안 보이는 유찰 건이면서 제목에도
    품목이 없으면 판단 불가라 None."""
    if any(kw in (bid_nm or "") for kw in MEAT_TITLE_KEYWORDS):
        return True
    if not participants:
        return None
    return any(_shipper_name(p) in MEAT_SPECIALISTS for p in participants)


def outcome_to_model_record(bid_id, outcome):
    """fetch_bid_outcome() 결과를 predictor.py가 쓰는 model_data.json 레코드 형식으로 변환.
    필요한 값이 없거나 이상하면 None(이 건은 학습 데이터로 못 쓴다는 뜻)."""
    info = outcome["info"]
    winner = outcome["winner"]
    yuchal = outcome.get("status") == "유찰"
    try:
        bgng_prc = int(info.get("BGNG_PRC") or 0)
        plnprc = int(info.get("ELCTRN_BID_PLNPRC") or 0)
        std_pct = float(info.get("PLNPRCE_SUCBD_STD") or 0)
        if yuchal:
            win_sajeong_pct, win_bid_amt = None, None
            n_participants = int(info.get("BID_CNT") or 0)  # 유찰은 참가업체 목록이 공개되지 않음
        else:
            win_sajeong_pct = float(winner.get("SAJEONG_PCT") or 0)
            win_bid_amt = int(winner.get("BID_CALC_AMT") or 0)
            n_participants = len(outcome["participants"])
    except (TypeError, ValueError):
        return None
    if bgng_prc <= 0 or plnprc <= 0 or std_pct <= 0 or (not yuchal and win_sajeong_pct <= 0):
        return None
    return {
        "bid_id": bid_id,
        "school": info.get("PURR_NM", ""),
        "bid_nm": info.get("BID_NM", ""),
        "pbanc": info.get("PBANC_YMD", ""),
        "bgng_prc": bgng_prc,
        "plnprc": plnprc,
        "plnprc_ratio": plnprc / bgng_prc,
        "std_pct": std_pct,
        "dcsn_mth": info.get("SUCBID_DCSN_MTH_CD", ""),
        "n_participants": n_participants,
        "win_sajeong_pct": win_sajeong_pct,
        "win_bid_amt": win_bid_amt,
        "margin": None if yuchal else win_sajeong_pct - std_pct,
        "yuchal": yuchal,
        "meat": is_meat_bid(info.get("BID_NM", ""), outcome["participants"]),
    }


def merge_company_stats(stats, record, participants):
    """record(한 건의 낙찰 결과)와 그 전체 참가업체 목록을 company_stats.json 누적치에 반영."""
    year = record["pbanc"][:4]
    for row in participants:
        name = (row.get("SHIPPER_NM") or "").replace("\xa0", " ").strip()
        if not name:
            continue
        cs = stats.setdefault(name, {
            "participations": 0, "wins": 0, "win_rate": 0, "win_amt_total": 0,
            "schools": {}, "last_pbanc": "", "by_year": {},
        })
        cs["participations"] += 1
        cs["schools"][record["school"]] = cs["schools"].get(record["school"], 0) + 1
        yr = cs["by_year"].setdefault(year, {"participations": 0, "wins": 0, "win_amt_total": 0, "win_rate": 0})
        yr["participations"] += 1
        is_win = row.get("BID_STT_NM") == "낙찰"  # RNK는 가격 순위가 아니라서 쓰지 않는다
        if is_win:
            cs["wins"] += 1
            cs["win_amt_total"] += record["win_bid_amt"]
            yr["wins"] += 1
            yr["win_amt_total"] += record["win_bid_amt"]
        if record["pbanc"] > cs["last_pbanc"]:
            cs["last_pbanc"] = record["pbanc"]

    for cs in stats.values():
        cs["win_rate"] = round(cs["wins"] / cs["participations"] * 100, 1) if cs["participations"] else 0
        for yr_stat in cs["by_year"].values():
            yr_stat["win_rate"] = round(yr_stat["wins"] / yr_stat["participations"] * 100, 1) if yr_stat["participations"] else 0


def load_json_file(path, default):
    if not os.path.exists(path):
        return default
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_json_file(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def update_historical_data(matches, config):
    """공고 결과가 새로 나올 때마다 model_data.json(낙찰예측 학습데이터)과
    company_stats.json(업체별 이력)을 계속 누적 갱신한다 - 한 번 만들고 끝나는
    정적 스냅샷이 아니라, 매일 실행될 때마다 지난 공고들의 개찰 결과를 확인해서
    새로 확정된 것만 반영한다.

    - pending_outcomes.json: 아직 개찰 결과를 기다리는 공고 목록(오늘 목록에 있는
      공고를 등록하고, 결과가 확정되면 지운다. 120일 넘게 확정 안 되면 포기하고 지운다)
    - 개찰일시로부터 최소 1일은 지나야 결과 조회를 시도한다(그 전엔 아직 안 올라옴).

    반환값: 이번 실행에서 새로 확정된 결과 목록(이메일 알림용). 각 항목은
    {school, bid_nm, is_win, our_sajeong_pct, our_rank, win_sajeong_pct, win_bid_amt,
    n_participants, participated} - participated=False면 우리가 그 건에 참여하지
    않았다는 뜻(그래도 이력 학습용으로는 반영됨)."""
    pending = load_json_file(PENDING_OUTCOMES_PATH, {})
    model_data = load_json_file(MODEL_DATA_PATH, [])
    company_stats = load_json_file(COMPANY_STATS_PATH, {})
    known_ids = {r["bid_id"] for r in model_data}
    newly_resolved = []

    today = datetime.now().strftime("%Y-%m-%d")
    for r in matches:
        bid_id = r.get("ETN_BID_ID")
        if not bid_id or bid_id in known_ids or bid_id in pending:
            continue
        d = r.get("_detail", {})
        opng_dt = d.get("OPNG_DT", "")
        if not opng_dt:
            continue  # 개찰일시를 모르면 나중에 언제 확인해야 할지도 알 수 없으므로 등록 보류
        pending[bid_id] = {"opng_dt": opng_dt, "first_seen": today}

    now = datetime.now()
    resolved_ids = []
    new_records = 0
    for bid_id, meta in list(pending.items()):
        if bid_id in known_ids:
            resolved_ids.append(bid_id)
            continue
        try:
            opng_dt = datetime.strptime(meta.get("opng_dt", "")[:14], "%Y%m%d%H%M%S")
        except (ValueError, TypeError):
            resolved_ids.append(bid_id)
            continue
        if (now - opng_dt).total_seconds() < 86400:
            continue  # 개찰 후 최소 1일은 지나야 결과가 올라옴

        outcome = fetch_bid_outcome(bid_id)
        if outcome:
            record = outcome_to_model_record(bid_id, outcome)
            if record:
                model_data.append(record)
                known_ids.add(bid_id)
                new_records += 1
                # 유찰은 예정가격만 기록(예측 학습에는 predictor.py가 제외). 참가업체 목록이
                # 공개되지 않아 업체 통계/개찰결과 알림 대상은 아니다.
                # 업체 통계(경쟁사 순위표)는 축산 입찰만 집계한다.
                if not record["yuchal"]:
                    if record["meat"] is not False:
                        merge_company_stats(company_stats, record, outcome["participants"])
                    newly_resolved.append(_build_result_notice(record, outcome))
            resolved_ids.append(bid_id)
        else:
            first_seen = meta.get("first_seen", "")
            try:
                too_old = (now - datetime.strptime(first_seen, "%Y-%m-%d")).days > 120
            except (ValueError, TypeError):
                too_old = True
            if too_old:
                resolved_ids.append(bid_id)  # 오래 지나도 결과가 안 나오면 유찰/취소로 보고 포기
        time.sleep(0.1)

    for bid_id in resolved_ids:
        pending.pop(bid_id, None)
    save_json_file(PENDING_OUTCOMES_PATH, pending)

    if new_records:
        save_json_file(MODEL_DATA_PATH, model_data)
        save_json_file(COMPANY_STATS_PATH, company_stats)
        log(f"  개찰 결과 신규 반영: {new_records}건 (누적 {len(model_data)}건, 대기중 {len(pending)}건)")

    return newly_resolved


def _build_result_notice(record, outcome):
    """방금 확정된 개찰 결과 하나를 이메일 알림용 dict로 변환.
    우리 회사(장기농장 미보축산)가 그 건에 참여했는지, 참여했다면 이겼는지까지 담는다."""
    our = next((p for p in outcome["participants"] if _shipper_name(p) == competitors.OUR_COMPANY), None)
    our_rank = None
    if our:
        try:
            our_sajeong_pct = float(our.get("SAJEONG_PCT") or 0)
        except (TypeError, ValueError):
            our_sajeong_pct = None
        is_win = our.get("BID_STT_NM") == "낙찰"
        # RNK는 가격 순위가 아니므로(유효/무효가 뒤섞여 나옴) 직접 계산한다:
        # 최저가 이상(유효) 업체들 중 금액이 낮은 순서. 미달이면 "무효".
        def _amt(p):
            try:
                return int(p.get("EFT_ALL_AMT") or 0)
            except (TypeError, ValueError):
                return 0
        plnprc, std_pct = record["plnprc"], record["std_pct"]
        if _amt(our) * 100 >= plnprc * std_pct:
            our_rank = 1 + sum(1 for p in outcome["participants"]
                               if p is not our and _amt(p) * 100 >= plnprc * std_pct and _amt(p) < _amt(our))
        else:
            our_rank = "무효"
    else:
        our_sajeong_pct = None
        is_win = None
    return {
        "school": record["school"],
        "bid_nm": record["bid_nm"],
        "participated": our is not None,
        "is_win": is_win,
        "our_sajeong_pct": our_sajeong_pct,
        "our_rank": our_rank,
        "win_sajeong_pct": record["win_sajeong_pct"],
        "win_bid_amt": record["win_bid_amt"],
        "n_participants": record["n_participants"],
    }


def matches_filter(row, item_keywords, exclude_keywords, now_str):
    # 지역(시/군)은 이미 API 요청 단계에서 P_CTPV_CD/P_SGG_CD로 서버가 걸러줬으므로
    # 여기서는 마감 여부와 품목 키워드만 확인하면 된다.
    if row.get("BID_END_DT", "") < now_str:
        return False  # 이미 마감된 공고는 제외
    bid_nm = row.get("BID_NM", "")
    # "식재료"는 "소액수의"만으로 걸리는 품목 불특정 통합구매 공고를 거르기 위한
    # exclude_keyword인데, "급식재료"라는 흔한 표현에 부분 문자열로 포함돼 있어서
    # 제목에 "육류"처럼 축산 품목이 명시된 공고까지 오탐지로 제외시키는 버그가 있었다
    # (2026-10-21 발견: 포항여자전자고등학교 "...급식재료 육류 구매..." 공고가 누락됨).
    # 품목명이 명확하면("소액수의" 자체는 품목 불특정이므로 제외) "식재료" exclude는 무시한다.
    specific_item_keywords = [kw for kw in item_keywords if kw != "소액수의"]
    has_specific_item = any(kw in bid_nm for kw in specific_item_keywords)
    for kw in exclude_keywords:
        if kw in bid_nm:
            if kw == "식재료" and has_specific_item:
                continue
            return False  # "부식"처럼 축산/육류 전용이 아닌 통합구매 공고는 제외
    return any(kw in bid_nm for kw in item_keywords)


def is_uncertain_match(bid_nm, item_keywords):
    """"소액수의"만으로 걸리고 제목에 축산 품목명이 명시돼있지 않은 애매한 매칭인지 확인.
    (제목에 품목이 안 적힌 소액수의 공고는 실제로 축산일 수도, 채소/수산물일 수도 있어서
    자동으로 확신할 수 없다 - 대신 [확인필요] 표시를 달아서 사람이 직접 확인하게 한다.)"""
    confirmed_kw = [kw for kw in item_keywords if kw != "소액수의"]
    return not any(kw in bid_nm for kw in confirmed_kw)


def fmt_dt(s):
    # e.g. 20260826090000000 -> 2026-08-26 09:00
    if not s or len(s) < 12:
        return s
    try:
        return f"{s[0:4]}-{s[4:6]}-{s[6:8]} {s[8:10]}:{s[10:12]}"
    except Exception:
        return s


def fmt_date(s):
    if not s or len(s) < 8:
        return s
    return f"{s[0:4]}-{s[4:6]}-{s[6:8]}"


def fmt_price(s):
    try:
        n = int(str(s).strip())
    except (ValueError, TypeError):
        return s or "-"
    if n <= 0:
        return "비공개"
    return f"{n:,}원"


def dday_info(bid_end_dt):
    """마감까지 남은 기간에 따라 (표시용 라벨, 색상 등급) 을 돌려준다."""
    try:
        end = datetime.strptime(bid_end_dt[:14], "%Y%m%d%H%M%S")
    except Exception:
        return "", "ok"
    delta_days = (end - datetime.now()).total_seconds() / 86400
    if delta_days <= 2:
        tier = "urgent"
    elif delta_days <= 5:
        tier = "soon"
    else:
        tier = "ok"
    d = max(0, round(delta_days))
    label = "D-DAY" if d == 0 else f"D-{d}"
    return label, tier


def dday_from_date(date8):
    """YYYYMMDD 형식 날짜까지 남은/지난 일수를 D-N / D-DAY / D+N 형태로 돌려준다."""
    try:
        target = datetime.strptime(date8[:8], "%Y%m%d").date()
    except Exception:
        return ""
    days = (target - datetime.now().date()).days
    if days > 0:
        return f"D-{days}"
    elif days == 0:
        return "D-DAY"
    return f"D+{-days}"


def html_escape(s):
    return (str(s or "")
            .replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def enrich_with_detail(matches):
    """목록 API에는 없는 기초가격/공고게시일/입찰기간/개찰일시·장소/자격조건 등을
    상세 API(selectBidDtl.do)로 보강한다. 매칭된 소수 건만 호출하므로 부담이 적다."""
    for r in matches:
        bid_id = r.get("ETN_BID_ID")
        if not bid_id:
            continue
        detail = fetch_bid_detail(bid_id)
        r["_detail"] = detail
        r["_prediction"] = compute_prediction(r, detail)
    return matches


def compute_prediction(r, detail):
    """과거 낙찰이력 기반 낙찰 확률/추천 입찰가 예측(predictor.py).
    기초가격이나 공고문 최저가(PLNPRCE_SUCBD_STD)를 못 구하면 조용히 None을 돌려준다
    (알림 자체는 예측 없이도 계속 진행되어야 하므로)."""
    try:
        school = r.get("PURR_NM", "")
        bgng_prc = int(detail.get("BGNG_PRC") or r.get("STRPRCE") or 0)
        min_price_pct = float(detail.get("PLNPRCE_SUCBD_STD") or 0)
        if not school or bgng_prc <= 0 or min_price_pct <= 0:
            return None
        # 소액수의(최저가 낙찰, 003)만 예측한다. 일반/제한입찰(적격심사)은
        # 모델이 다루는 입찰 구조가 아니라 추천값이 의미 없음.
        dcsn = detail.get("SUCBID_DCSN_MTH_CD", "")
        if dcsn and dcsn != "003":
            return None
        return predictor.predict(school, bgng_prc, min_price_pct)
    except Exception as e:
        log(f"  WARNING: 낙찰 예측 계산 실패: {e}")
        return None


def format_prediction_text(pred):
    """예측 결과를 이메일용 텍스트 블록으로 포맷. pred가 None이면 빈 문자열."""
    if not pred:
        return ""
    lines = [f"   ── 낙찰 예측 (과거 {pred['source']} 기반, 참여 {pred['n_participants']}개사 {pred['n_note']}) ──"]
    for t in pred["tiers"]:
        lines.append(
            f"     {t['label']:<4} {t['ratio']:.2f}% -> {t['amount']:,}원  "
            f"(이 공고 예상확률 약 {t['prob']}% / 등급 검증성공률 {t['backtest_rate']:.1f}% / "
            f"등급 검증무효율 {t['invalid_rate']:.1f}%)"
        )
    lines.append(
        "     ※ 참고용 통계 추정치이며 실제 결과를 보장하지 않습니다. 학교별로 최적화된\n"
        "       여유폭을 쓰지만, 예정가격 추첨이 낮게 나오면 최저가 미달로 무효 처리될 수\n"
        "       있습니다(등급별 무효위험은 위 '등급 검증무효율' 참고, 이 학교 실측 확률은 '예상확률').\n"
    )
    return "\n".join(lines) + "\n"


def format_result_notice(result):
    """방금 확정된 개찰 결과 하나를 이메일용 텍스트 블록으로 포맷."""
    if not result["participated"]:
        outcome_label = "우리 미참여"
    elif result["is_win"]:
        outcome_label = "★ 낙찰 성공"
    else:
        outcome_label = "낙찰 실패"
    lines = [f"■ [{outcome_label}] {result['bid_nm']}", f"   수요기관: {result['school']}"]
    if result["participated"]:
        rank_txt = "최저가 미달(무효)" if result["our_rank"] == "무효" else f"유효 {result['our_rank']}위"
        lines.append(f"   우리 사정률: {result['our_sajeong_pct']}% ({rank_txt} / 참여 {result['n_participants']}개사)")
    else:
        lines.append(f"   참여사수: {result['n_participants']}개사")
    lines.append(f"   낙찰: {result['win_sajeong_pct']}% · {result['win_bid_amt']:,}원")
    return "\n".join(lines) + "\n"


def send_email(matches, new_count, config, newly_resolved=None, g2b_items=None):
    """matches: 현재 조건에 맞는 전체 목록(신규가 맨 앞에, 그다음 기존이 마감순).
    그 중 신규인 것만 앞에 [신규] 표시를 붙여서, 한 메일 안에서 전체 현황 +
    무엇이 새로 생겼는지를 같이 보여준다.
    newly_resolved: 이번 실행에서 새로 개찰 결과가 확정된 건들(있으면 메일 맨
    위에 별도 섹션으로 알린다).
    g2b_items: 나라장터 진행중 공고 [(row, is_new), ...] (g2b.collect 결과).
    신규(학교급식/나라장터)도 개찰결과도 없으면 호출하지 않는다(호출부에서 체크)."""
    smtp_cfg = config["smtp"]
    recipients = [e.strip() for e in config["recipient_email"].split(",") if e.strip()]
    newly_resolved = newly_resolved or []
    g2b_items = g2b_items or []
    g2b_new_count = sum(1 for _, is_new in g2b_items if is_new)

    result_section = ""
    if newly_resolved:
        result_section = (
            f"■■■ 오늘 확정된 개찰 결과 {len(newly_resolved)}건 ■■■\n\n"
            + "\n".join(format_result_notice(r) for r in newly_resolved)
            + "\n"
        )

    lines = []
    for r, is_new in matches:
        d = r.get("_detail", {})
        base_price = d.get("BGNG_PRC") or r.get("STRPRCE", "")
        opng_place = d.get("DOG_ADDR") or r.get("DLVRY_PLACE", "")
        flag = "[신규] " if is_new else "[기존] "
        uncertain_flag = "[확인필요] " if r.get("_uncertain") else ""
        lines.append(
            f"■ {flag}{uncertain_flag}{r.get('BID_NM','')}\n"
            f"   수요기관: {r.get('PURR_NM','')}\n"
            f"   전자입찰번호: {r.get('ETN_BID_NO','')}\n"
            f"   진행상태: {r.get('ETN_BID_STT_NM','')}\n"
            f"   기초가격: {fmt_price(base_price)}\n"
            f"   공고게시일: {fmt_date(d.get('PBANC_YMD') or r.get('PBANC_YMD',''))}\n"
            f"   입찰기간: {fmt_dt(d.get('BID_BGNG_DT',''))} ~ {fmt_dt(d.get('BID_END_DT') or r.get('BID_END_DT',''))}\n"
            f"   개찰일시: {fmt_dt(d.get('OPNG_DT',''))} ({dday_info(d.get('OPNG_DT',''))[0]})\n"
            f"   개찰장소: {opng_place}\n"
            f"   납품기간: {fmt_date(r.get('DLVRY_STRT_DT',''))} ~ {fmt_date(r.get('DLVRY_END_DT',''))} ({dday_from_date(r.get('DLVRY_STRT_DT',''))})\n"
            f"   지역제한: {d.get('LIMIT_CONDITION_NM') or r.get('LIMIT_CONDITION_NM','')}\n"
            f"   낙찰방법: {d.get('SUCBD_DECISION_MTHD_NM') or r.get('SUCBD_DECISION_MTHD_NM','')}\n"
            + (f"   자격조건: {d.get('ETC_QLFC_LMT_CN')}\n" if d.get("ETC_QLFC_LMT_CN") else "")
            + format_prediction_text(r.get("_prediction"))
        )

    body = (
        result_section
        + g2b.format_email_section(g2b_items)
        + ("■■■ 학교급식(eaT) 공고 ■■■\n\n" if g2b_items else "")
        + f"신규 {new_count}건 (현재 조건에 맞는 전체 {len(matches)}건 중)\n\n"
        + "\n".join(lines)
        + f"\n\n※ [확인필요] 표시는 제목에 품목명이 안 적혀있어 축산물인지 자동으로 확신할 수 없는 소액수의 공고입니다. 직접 확인해주세요.\n"
        + f"※ 상세/공고문 확인: {REFERER} (로그인 후 '입찰정보 > 입찰공고' 메뉴)\n"
    )

    subject_parts = [f"신규 {new_count}건"]
    if g2b_new_count:
        subject_parts.append(f"나라장터 신규 {g2b_new_count}건")
    if newly_resolved:
        subject_parts.append(f"개찰결과 {len(newly_resolved)}건")
    subject_parts.append(f"전체 {len(matches)}건")
    msg = MIMEText(body, "plain", "utf-8")
    msg["Subject"] = Header(f"[입찰정보 알리미] {' · '.join(subject_parts)} ({config['region_keyword']})", "utf-8")
    msg["From"] = f"{smtp_cfg['from_name']} <{smtp_cfg['user']}>"
    msg["To"] = ", ".join(recipients)

    with smtplib.SMTP(smtp_cfg["host"], smtp_cfg["port"]) as server:
        server.starttls()
        server.login(smtp_cfg["user"], smtp_cfg["app_password"])
        server.sendmail(smtp_cfg["user"], recipients, msg.as_string())


DASHBOARD_CSS = """
  :root {
    --bg: #f5f3ee;
    --surface: #ffffff;
    --surface-2: #eaf0ee;
    --ink: #1c211f;
    --ink-dim: #5c6360;
    --ink-faint: #6f766f;
    --accent: #1f5e57;
    --accent-soft: #dcebe8;
    --urgent: #b23a2c;
    --urgent-soft: #f6e2de;
    --soon: #93641a;
    --soon-soft: #f3e7d3;
    --ok: #2f7d4f;
    --ok-soft: #dcefe1;
    --border: #e1ddd2;
    --shadow: 0 1px 2px rgba(28,33,31,.04), 0 4px 16px rgba(28,33,31,.05);
  }
  @media (prefers-color-scheme: dark) {
    :root:not([data-theme="light"]) {
      --bg: #14181a; --surface: #1b2122; --surface-2: #202927;
      --ink: #edf1ee; --ink-dim: #a7b0ab; --ink-faint: #74807a;
      --accent: #63cabb; --accent-soft: #1e3532;
      --urgent: #ff8770; --urgent-soft: #3a2320;
      --soon: #e8b45a; --soon-soft: #362a17;
      --ok: #74d999; --ok-soft: #1c3325;
      --border: #2b3335; --shadow: 0 1px 2px rgba(0,0,0,.3), 0 4px 20px rgba(0,0,0,.35);
    }
  }
  :root[data-theme="dark"] {
    --bg: #14181a; --surface: #1b2122; --surface-2: #202927;
    --ink: #edf1ee; --ink-dim: #a7b0ab; --ink-faint: #74807a;
    --accent: #63cabb; --accent-soft: #1e3532;
    --urgent: #ff8770; --urgent-soft: #3a2320;
    --soon: #e8b45a; --soon-soft: #362a17;
    --ok: #74d999; --ok-soft: #1c3325;
    --border: #2b3335; --shadow: 0 1px 2px rgba(0,0,0,.3), 0 4px 20px rgba(0,0,0,.35);
  }
  * { box-sizing: border-box; }
  body { margin: 0; background: var(--bg); color: var(--ink);
    font-family: "Pretendard", "Malgun Gothic", sans-serif; line-height: 1.5; }
  .page { max-width: 920px; margin: 0 auto; padding: 48px 24px 80px; }
  header { display: flex; flex-direction: column; gap: 6px; margin-bottom: 8px; }
  .eyebrow { font-size: 12.5px; font-weight: 600; letter-spacing: .09em;
    text-transform: uppercase; color: var(--accent); }
  h1 { font-family: "Pretendard", "Malgun Gothic", sans-serif; font-weight: 700;
    font-size: clamp(26px, 4vw, 34px); margin: 0; text-wrap: balance; letter-spacing: -.02em; }
  .subhead { color: var(--ink-dim); font-size: 15px; max-width: 60ch; }
  .keyword-line { font-size: 13px; color: var(--ink-dim); margin-top: 10px; }
  .keyword-line .k { color: var(--ink-faint); margin-right: 6px; }
  .keyword-line .v { color: var(--accent); font-weight: 500; }
  .stat-row { display: grid; grid-template-columns: repeat(auto-fit, minmax(140px, 1fr));
    gap: 12px; margin: 24px 0 32px; }
  .stat { background: var(--surface); border: 1px solid var(--border); border-radius: 10px;
    padding: 16px 18px; box-shadow: var(--shadow); }
  .stat .num { font-family: "Pretendard", "Malgun Gothic", sans-serif; font-variant-numeric: tabular-nums;
    font-size: 24px; font-weight: 600; color: var(--ink); }
  .stat .label { font-size: 12.5px; color: var(--ink-faint); margin-top: 2px; }
  .section-label { font-size: 13px; font-weight: 600; letter-spacing: .04em; color: var(--ink-dim);
    margin: 0 0 14px; display: flex; align-items: baseline; gap: 8px; }
  .section-label .count { font-family: "IBM Plex Mono", monospace; color: var(--accent); }
  .cards { display: flex; flex-direction: column; gap: 10px; }
  .card { background: var(--surface); border: 1px solid var(--border); border-radius: 10px;
    padding: 14px 18px; box-shadow: var(--shadow); display: grid;
    grid-template-columns: 1fr auto; gap: 8px 16px; }
  .card.is-new { border-color: color-mix(in srgb, var(--accent) 45%, var(--border)); }
  .card-title-row { display: flex; align-items: flex-start; gap: 8px; flex-wrap: wrap; }
  .new-flag { font-size: 10px; font-weight: 700; letter-spacing: .06em; background: var(--accent);
    color: var(--surface); padding: 1px 6px; border-radius: 4px; margin-top: 3px; flex-shrink: 0; }
  .uncertain-flag { font-size: 10px; font-weight: 700; letter-spacing: .06em; background: var(--soon-soft);
    color: var(--soon); padding: 1px 6px; border-radius: 4px; margin-top: 3px; flex-shrink: 0; }
  .card-title { font-family: "Pretendard", "Malgun Gothic", sans-serif; font-size: 15px; font-weight: 700;
    line-height: 1.4; text-wrap: balance; letter-spacing: -.01em; }
  .deadline-chip { justify-self: end; align-self: start; display: flex; flex-direction: column;
    align-items: flex-end; gap: 1px; padding: 5px 10px; border-radius: 7px;
    font-family: "IBM Plex Mono", monospace; white-space: nowrap; }
  .deadline-chip .d-label { font-size: 9.5px; font-weight: 600; letter-spacing: .05em;
    font-family: "Pretendard", sans-serif; }
  .deadline-chip .d-time { font-size: 13px; font-weight: 600; font-variant-numeric: tabular-nums; }
  .deadline-chip.urgent { background: var(--urgent-soft); color: var(--urgent); }
  .deadline-chip.soon   { background: var(--soon-soft);   color: var(--soon); }
  .deadline-chip.ok     { background: var(--ok-soft);     color: var(--ok); }
  .meta-grid { grid-column: 1 / -1; display: grid;
    grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 8px 20px;
    border-top: 1px solid var(--border); padding-top: 11px; margin-top: 1px; }
  .meta-item.wide { grid-column: span 2; }
  .meta-item .k { font-size: 11px; color: var(--ink-faint); letter-spacing: .02em; }
  .meta-item .v { font-size: 13px; font-weight: 500; color: var(--ink); margin-top: 2px;
    line-height: 1.4; }
  .meta-item .v.mono { font-family: "IBM Plex Mono", monospace; font-variant-numeric: tabular-nums; }
  .meta-item.wide .v.mono { white-space: nowrap; }
  .tags { grid-column: 1 / -1; display: flex; gap: 5px; flex-wrap: wrap; }
  .tag { font-size: 11px; background: var(--accent-soft); color: var(--accent);
    padding: 2px 9px; border-radius: 999px; font-weight: 500; }
  .qlfc-note { grid-column: 1 / -1; border-top: 1px dashed var(--border); padding-top: 9px;
    margin-top: 1px; font-size: 12.5px; line-height: 1.65; color: var(--ink-dim); }
  .qlfc-note .k { display: block; font-size: 11px; color: var(--ink-faint);
    letter-spacing: .02em; margin-bottom: 3px; }
  .predict-box { grid-column: 1 / -1; border-top: 1px solid var(--border); padding-top: 11px;
    margin-top: 1px; }
  .predict-head { display: flex; align-items: baseline; gap: 8px; margin-bottom: 8px; }
  .predict-head .k { font-size: 11px; color: var(--ink-faint); letter-spacing: .02em; }
  .predict-head .v { font-size: 11.5px; color: var(--ink-dim); }
  .predict-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(130px, 1fr)); gap: 8px; }
  .predict-tier { border-radius: 8px; padding: 8px 10px; background: var(--surface-2); }
  .predict-tier.t-aggr { background: var(--urgent-soft); }
  .predict-tier.t-std  { background: var(--soon-soft); }
  .predict-tier.t-cons { background: var(--ok-soft); }
  .predict-tier.t-safe { background: var(--accent-soft); }
  .predict-tier .p-label { font-size: 10.5px; font-weight: 700; letter-spacing: .03em; }
  .predict-tier.t-aggr .p-label { color: var(--urgent); }
  .predict-tier.t-std  .p-label { color: var(--soon); }
  .predict-tier.t-cons .p-label { color: var(--ok); }
  .predict-tier.t-safe .p-label { color: var(--accent); }
  .predict-tier .p-amt { font-family: "IBM Plex Mono", monospace; font-size: 13px; font-weight: 600;
    color: var(--ink); margin-top: 3px; white-space: nowrap; }
  .predict-tier .p-prob { font-size: 11px; color: var(--ink-dim); margin-top: 2px; }
  .predict-note { grid-column: 1 / -1; font-size: 11px; color: var(--ink-faint); margin-top: 8px; }
  .competitor-section { margin: 32px 0 40px; }
  .competitor-head { display: flex; align-items: baseline; justify-content: space-between;
    flex-wrap: wrap; gap: 8px 16px; margin-bottom: 14px; }
  .competitor-head .section-label { margin: 0; }
  .year-tabs { display: flex; gap: 4px; flex-wrap: wrap; }
  .year-tab { font-family: "IBM Plex Mono", monospace; font-size: 12px; font-weight: 500;
    color: var(--ink-dim); background: var(--surface); border: 1px solid var(--border);
    border-radius: 999px; padding: 4px 12px; cursor: pointer; }
  .year-tab:hover { color: var(--ink); }
  .year-tab.active { background: var(--accent); border-color: var(--accent); color: var(--surface); font-weight: 600; }
  .mibo-highlight { background: var(--accent-soft); border: 1px solid color-mix(in srgb, var(--accent) 40%, var(--border));
    border-radius: 10px; padding: 16px 20px; margin-bottom: 16px; display: grid;
    grid-template-columns: repeat(auto-fit, minmax(140px, 1fr)); gap: 10px 20px; }
  .mibo-highlight .m-name { grid-column: 1 / -1; font-size: 13px; font-weight: 600; color: var(--accent);
    margin-bottom: 2px; }
  .mibo-highlight .m-stat .m-num { font-family: "Pretendard", "Malgun Gothic", sans-serif;
    font-variant-numeric: tabular-nums; font-size: 19px; font-weight: 700; color: var(--ink); white-space: nowrap; }
  .mibo-highlight .m-stat .m-label { font-size: 11.5px; color: var(--ink-dim); margin-top: 1px; }
  .leaderboard-wrap { overflow-x: auto; background: var(--surface); border: 1px solid var(--border);
    border-radius: 10px; box-shadow: var(--shadow); }
  .leaderboard { width: 100%; border-collapse: collapse; font-size: 13px; white-space: nowrap; }
  .leaderboard th { text-align: left; font-size: 11px; font-weight: 600; color: var(--ink-faint);
    letter-spacing: .02em; padding: 10px 14px; border-bottom: 1px solid var(--border); }
  .leaderboard td { padding: 9px 14px; border-bottom: 1px solid var(--border); color: var(--ink); }
  .leaderboard tbody tr:last-child td { border-bottom: none; }
  .leaderboard tr.is-us { background: var(--accent-soft); font-weight: 600; }
  .leaderboard td.num, .leaderboard td.amt { font-family: "IBM Plex Mono", monospace; font-variant-numeric: tabular-nums; }
  .leaderboard td.rank { color: var(--ink-faint); font-family: "IBM Plex Mono", monospace; }
  .wr-cell { display: flex; align-items: center; gap: 8px; }
  .wr-bar-track { background: var(--surface-2); border-radius: 4px; height: 6px; width: 56px; overflow: hidden; flex-shrink: 0; }
  .wr-bar-fill { background: var(--accent); height: 100%; }
  .is-us .wr-bar-fill { background: var(--accent); }
  .competitor-note { font-size: 11.5px; color: var(--ink-faint); margin-top: 10px; }
  footer { margin-top: 48px; padding-top: 20px; border-top: 1px solid var(--border);
    color: var(--ink-faint); font-size: 12.5px; line-height: 1.7; }
  footer code { font-family: "IBM Plex Mono", monospace; background: var(--surface-2);
    padding: 1px 5px; border-radius: 4px; }
  @media (max-width: 560px) {
    .card { grid-template-columns: 1fr; }
    .deadline-chip { justify-self: start; align-items: flex-start; }
  }
"""


def password_gate_html(password):
    """단순 클라이언트 사이드 비밀번호 입력창. 진짜 보안은 아니고(페이지 소스에 값이
    그대로 보임) 우연히 링크로 들어온 사람을 막는 정도의 용도. password가 비어있으면
    아무것도 넣지 않는다(비밀번호 없이 그대로 공개). 한 번 맞히면 같은 브라우저에서는
    다시 안 물어본다(localStorage)."""
    if not password:
        return ""
    pw_js = json.dumps(password)
    return f"""<script>
(function() {{
  var PW = {pw_js};
  if (localStorage.getItem('bn_unlocked') === PW) return;
  var overlay = document.createElement('div');
  overlay.style.cssText = 'position:fixed;inset:0;background:#f5f3ee;display:flex;' +
    'align-items:center;justify-content:center;font-family:sans-serif;z-index:9999;';
  overlay.innerHTML = '<div style="text-align:center">' +
    '<p style="margin-bottom:10px">비밀번호를 입력하세요</p>' +
    '<input type="password" id="bn_pw" style="padding:8px;font-size:16px;border:1px solid #ccc;border-radius:6px">' +
    '<button id="bn_go" style="padding:8px 16px;margin-left:6px;border-radius:6px;border:1px solid #ccc;cursor:pointer">확인</button>' +
    '<p id="bn_err" style="color:#b23a2c;display:none;margin-top:8px">비밀번호가 틀렸습니다</p></div>';
  document.body.appendChild(overlay);
  function check() {{
    var v = document.getElementById('bn_pw').value;
    if (v === PW) {{
      localStorage.setItem('bn_unlocked', PW);
      overlay.remove();
    }} else {{
      document.getElementById('bn_err').style.display = 'block';
    }}
  }}
  document.getElementById('bn_go').addEventListener('click', check);
  document.getElementById('bn_pw').addEventListener('keydown', function(e) {{
    if (e.key === 'Enter') check();
  }});
  document.getElementById('bn_pw').focus();
}})();
</script>"""


_TIER_CLASS = {"공격적": "t-aggr", "표준": "t-std", "보수적": "t-cons", "최대안전": "t-safe"}


def predict_box_html(pred):
    """예측 결과를 카드 안에 넣을 HTML 블록으로 렌더링. pred가 None이면 빈 문자열."""
    if not pred:
        return ""
    tiers_html = "".join(f"""
        <div class="predict-tier {_TIER_CLASS.get(t['label'], '')}">
          <div class="p-label">{html_escape(t['label'])}</div>
          <div class="p-amt">{t['amount']:,}원</div>
          <div class="p-prob">{t['ratio']:.2f}% · 예상 {t['prob']}% · 무효위험 {t['invalid_rate']:.0f}%</div>
        </div>""" for t in pred["tiers"])
    return f"""
      <div class="predict-box">
        <div class="predict-head">
          <span class="k">낙찰 예측</span>
          <span class="v">{html_escape(pred['source'])} · 예상참여 {pred['n_participants']}개사({html_escape(pred['n_note'])})</span>
        </div>
        <div class="predict-grid">{tiers_html}
        </div>
        <div class="predict-note">참고용 통계 추정치이며 실제 결과를 보장하지 않습니다. 학교별로 최적화된 여유폭을 쓰지만
        예정가격 추첨이 낮게 나오면 최저가 미달로 무효 처리될 수 있습니다(등급별 무효위험 위 참고, 174건 백테스트 검증).</div>
      </div>"""


def _competitor_view_html(period_key, period_label, year, active):
    """경쟁 현황의 한 기간(전체 또는 특정 연도) 뷰 하나를 렌더링."""
    us = competitors.get_us(year=year)
    board = competitors.get_leaderboard(year=year, min_participations=3, top_n=8)
    if not board:
        return ""

    us_block = ""
    if us:
        rank = next((r["rank"] for r in board if r["is_us"]), None)
        rank_html = (f'<div class="m-stat"><div class="m-num">#{rank}</div>'
                     f'<div class="m-label">낙찰횟수 순위</div></div>') if rank else ""
        us_block = f"""
      <div class="mibo-highlight">
        <div class="m-name">{html_escape(us['name'])} (우리 회사) · {period_label}</div>
        <div class="m-stat"><div class="m-num">{us['participations']}</div><div class="m-label">참여</div></div>
        <div class="m-stat"><div class="m-num">{us['wins']}</div><div class="m-label">낙찰</div></div>
        <div class="m-stat"><div class="m-num">{us['win_rate']}%</div><div class="m-label">낙찰률</div></div>
        <div class="m-stat"><div class="m-num">{us['win_amt_total']:,}원</div><div class="m-label">낙찰총액</div></div>
        {rank_html}
      </div>"""

    rows_html = "".join(f"""
        <tr class="{'is-us' if r['is_us'] else ''}">
          <td class="rank">{r['rank']}</td>
          <td>{html_escape(r['name'])}{' (우리)' if r['is_us'] else ''}</td>
          <td class="num">{r['participations']}</td>
          <td class="num">{r['wins']}</td>
          <td><div class="wr-cell"><div class="wr-bar-track"><div class="wr-bar-fill" style="width:{min(100, r['win_rate']):.0f}%"></div></div>{r['win_rate']}%</div></td>
          <td class="amt">{r['win_amt_total']:,}원</td>
          <td>{fmt_date(r['last_pbanc'])}</td>
        </tr>""" for r in board)

    return f"""
    <div class="competitor-view" data-period-view="{period_key}" {'' if active else 'hidden'}>
      {us_block}
      <div class="leaderboard-wrap">
        <table class="leaderboard">
          <thead><tr><th>#</th><th>업체</th><th>참여</th><th>낙찰</th><th>낙찰률</th><th>낙찰총액</th><th>최근활동</th></tr></thead>
          <tbody>{rows_html}
          </tbody>
        </table>
      </div>
    </div>"""


def competitor_section_html():
    """미보축산 현황 + 경쟁사 순위표(전체/연도별 탭). company_stats.json이 없으면
    조용히 빈 문자열을 돌려준다. company_stats.json은 매일 실행되는
    update_historical_data()가 개찰 결과가 새로 나올 때마다 계속 누적 갱신한다."""
    years = competitors.available_years()
    all_view = _competitor_view_html("all", "전체 기간", None, active=True)
    if not all_view:
        return ""
    year_views = "".join(
        _competitor_view_html(y, f"{y}년", y, active=False) for y in years
    )
    tabs_html = '<button type="button" class="year-tab active" data-period="all">전체</button>' + "".join(
        f'<button type="button" class="year-tab" data-period="{y}">{y}</button>' for y in years
    )

    return f"""
  <div class="competitor-section">
    <div class="competitor-head">
      <p class="section-label">경쟁 현황 <span class="count">누적 이력</span></p>
      <div class="year-tabs">{tabs_html}</div>
    </div>
    {all_view}
    {year_views}
    <div class="competitor-note">낙찰횟수 기준 상위 업체 + 미보축산(참여 3건 미만 소규모 업체는 표에서 제외, 단 미보축산은 항상 표시). 과거 이력 기준이며 향후 결과를 보장하지 않습니다.</div>
  </div>
  <script>
  (function() {{
    var tabs = document.querySelectorAll('.year-tab');
    var views = document.querySelectorAll('.competitor-view');
    tabs.forEach(function(btn) {{
      btn.addEventListener('click', function() {{
        var period = btn.getAttribute('data-period');
        tabs.forEach(function(b) {{ b.classList.toggle('active', b === btn); }});
        views.forEach(function(v) {{ v.hidden = v.getAttribute('data-period-view') !== period; }});
      }});
    }});
  }})();
  </script>"""


def write_dashboard(matches, seen_before_this_run, config):
    matches_sorted = sorted(matches, key=lambda r: r.get("BID_END_DT", ""))
    region = config["region_keyword"]
    new_count = sum(1 for r in matches_sorted if r.get("ETN_BID_ID") not in seen_before_this_run)

    cards_html = []
    for r in matches_sorted:
        d = r.get("_detail", {})
        is_new = r.get("ETN_BID_ID") not in seen_before_this_run
        base_price = d.get("BGNG_PRC") or r.get("STRPRCE", "")
        opng_place = html_escape(d.get("DOG_ADDR") or r.get("DLVRY_PLACE", ""))
        qlfc_cn = d.get("ETC_QLFC_LMT_CN", "")
        bid_nm = r.get("BID_NM", "")
        matched_kw = [kw for kw in config["item_keywords"] if kw in bid_nm]
        limit_cond = d.get("LIMIT_CONDITION_NM") or r.get("LIMIT_CONDITION_NM", "")
        tags = matched_kw + ([limit_cond] if limit_cond else [])
        tags_html = "".join(f'<span class="tag">{html_escape(t)}</span>' for t in tags)
        d_label, d_tier = dday_info(d.get("BID_END_DT") or r.get("BID_END_DT", ""))

        cards_html.append(f"""
    <div class="card {'is-new' if is_new else ''}">
      <div class="card-title-row">
        {'<span class="new-flag">NEW</span>' if is_new else ''}
        {'<span class="uncertain-flag">확인필요</span>' if r.get("_uncertain") else ''}
        <span class="card-title">{html_escape(bid_nm)}</span>
      </div>
      <div class="deadline-chip {d_tier}">
        <span class="d-label">마감 {d_label}</span>
        <span class="d-time">{fmt_dt(d.get('BID_END_DT') or r.get('BID_END_DT',''))}</span>
      </div>
      <div class="meta-grid">
        <div class="meta-item"><div class="k">수요기관</div><div class="v">{html_escape(r.get('PURR_NM',''))}</div></div>
        <div class="meta-item"><div class="k">기초가격</div><div class="v mono">{fmt_price(base_price)}</div></div>
        <div class="meta-item"><div class="k">공고게시일</div><div class="v mono">{fmt_date(d.get('PBANC_YMD') or r.get('PBANC_YMD',''))}</div></div>
        <div class="meta-item wide"><div class="k">입찰기간</div><div class="v mono">{fmt_dt(d.get('BID_BGNG_DT',''))} ~ {fmt_dt(d.get('BID_END_DT') or r.get('BID_END_DT',''))}</div></div>
        <div class="meta-item"><div class="k">개찰일시</div><div class="v mono">{fmt_dt(d.get('OPNG_DT',''))} ({dday_info(d.get('OPNG_DT',''))[0]})</div></div>
        <div class="meta-item wide"><div class="k">개찰장소</div><div class="v">{opng_place}</div></div>
        <div class="meta-item wide"><div class="k">납품기간</div><div class="v mono">{fmt_date(r.get('DLVRY_STRT_DT',''))} ~ {fmt_date(r.get('DLVRY_END_DT',''))} ({dday_from_date(r.get('DLVRY_STRT_DT',''))})</div></div>
        <div class="meta-item wide"><div class="k">낙찰방법 · 계약방법</div><div class="v">{html_escape(d.get('SUCBD_DECISION_MTHD_NM') or r.get('SUCBD_DECISION_MTHD_NM',''))} · {html_escape(d.get('CNTRCT_FORM_NM',''))}</div></div>
        <div class="meta-item"><div class="k">전자입찰번호</div><div class="v mono">{r.get('ETN_BID_NO','')}</div></div>
      </div>
      {f'<div class="qlfc-note"><span class="k">자격조건</span>{html_escape(qlfc_cn)}</div>' if qlfc_cn else ''}
      {f'<div class="tags">{tags_html}</div>' if tags else ''}
      {predict_box_html(r.get("_prediction"))}
    </div>""")

    html = f"""<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<title>{region} 축산·육류 입찰 알리미</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=IBM+Plex+Mono:wght@400;500&display=swap" rel="stylesheet">
<link rel="stylesheet" as="style" crossorigin
  href="https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/dist/web/static/pretendard.css">
<style>{DASHBOARD_CSS}</style>
</head>
<body>
{password_gate_html(config.get("page_password", ""))}
<div class="page">
  <header>
    <div class="eyebrow">공공급식통합플랫폼 · 자동 수집</div>
    <h1>{region} 축산·육류 입찰 알리미</h1>
    <div class="subhead">전국 학교급식 입찰공고 중 배송지가 {region}시인 건만 걸러 모았습니다.</div>
    <div class="keyword-line"><span class="k">필터 키워드</span><span class="v">{' · '.join(config['item_keywords'])}</span></div>
  </header>
  <div class="stat-row">
    <div class="stat"><div class="num">{len(matches_sorted)}</div><div class="label">조건에 맞는 공고</div></div>
    <div class="stat"><div class="num">{new_count}</div><div class="label">신규 (이번 실행)</div></div>
    <div class="stat"><div class="num">{region}</div><div class="label">지역 필터</div></div>
    <div class="stat"><div class="num">{datetime.now().month}월 {datetime.now().day}일</div><div class="label">수집 시각 {datetime.now():%H:%M}</div></div>
  </div>
  {competitor_section_html()}
  <p class="section-label">진행중인 공고 <span class="count">{len(matches_sorted)}건</span></p>
  <div class="cards">
    {"".join(cards_html) if cards_html else '<p style="color:var(--ink-dim)">현재 조건에 맞는 공고가 없습니다.</p>'}
  </div>
  <footer>
    이 페이지는 {datetime.now():%Y-%m-%d %H:%M} 수집 결과입니다. 실시간 데이터가 아니라, 하루 한 번(오전 7시) 자동 실행되어 갱신됩니다.<br>
    새 공고는 이메일로 별도 안내됩니다. 기초가격·입찰기간·개찰일시 등은 공고 목록 API와 별도로,
    건별 상세 API(<code>selectBidDtl.do</code>)를 추가 호출해 보강한 값입니다.<br>
    <span class="uncertain-flag" style="margin-top:8px;display:inline-block">확인필요</span> 표시는 제목에 품목명이 안 적혀있어
    축산물인지 자동으로 확신할 수 없는 소액수의 공고입니다. 직접 확인해주세요.
  </footer>
</div>
</body>
</html>
"""
    with open(DASHBOARD_PATH, "w", encoding="utf-8") as f:
        f.write(html)

    if config.get("github_pages", {}).get("enabled"):
        os.makedirs(SITE_DIR, exist_ok=True)
        with open(SITE_INDEX_PATH, "w", encoding="utf-8") as f:
            f.write(html)


def publish_to_github(config):
    """site/index.html 을 GitHub 저장소로 push 해서 GitHub Pages 링크가
    최신 상태로 유지되게 한다. site/ 가 이미 git 저장소로 초기화되어
    (git init + remote add + 최초 push) 있어야 동작한다.
    (GitHub Actions 배포에서는 워크플로 자체가 커밋/푸시를 처리하므로 보통 비활성 상태로 둔다.)"""
    gh_cfg = config.get("github_pages", {})
    if not gh_cfg.get("enabled"):
        return
    if not os.path.isdir(os.path.join(SITE_DIR, ".git")):
        log("  WARNING: site/ 가 아직 git 저장소로 초기화되지 않아 GitHub 발행을 건너뜁니다 (README 참고)")
        return

    commit_msg = f"update {datetime.now():%Y-%m-%d %H:%M}"
    try:
        subprocess.run(["git", "add", "index.html"], cwd=SITE_DIR, check=True,
                        capture_output=True, text=True)
        diff = subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=SITE_DIR)
        if diff.returncode == 0:
            log("  변경사항 없음 -> git push 생략")
            return
        subprocess.run(["git", "commit", "-m", commit_msg], cwd=SITE_DIR, check=True,
                        capture_output=True, text=True)
        subprocess.run(["git", "push"], cwd=SITE_DIR, check=True,
                        capture_output=True, text=True)
        log("  GitHub Pages 로 발행 완료")
    except subprocess.CalledProcessError as e:
        log(f"  WARNING: GitHub 발행 실패: {e.stderr or e}")


def main():
    config = load_config()
    seen = load_seen()  # {etn_bid_id: first_seen_iso_date}

    log(f"입찰공고 수집 시작 ({config['region_keyword']} 지역만 서버에서 필터링)")
    all_rows = fetch_all_bids(config["bid_status_code"], config["ctpv_cd"], config["sgg_cd"], config["page_size"])
    log(f"{config['region_keyword']} 지역 공고 {len(all_rows)}건 수집")

    now_str = datetime.now().strftime("%Y%m%d%H%M%S%f")[:17]
    matches = [r for r in all_rows if matches_filter(r, config["item_keywords"], config.get("exclude_keywords", []), now_str)]
    log(f"품목 키워드에 맞는 공고 {len(matches)}건")
    for r in matches:
        r["_uncertain"] = is_uncertain_match(r.get("BID_NM", ""), config["item_keywords"])
    uncertain_count = sum(1 for r in matches if r["_uncertain"])
    if uncertain_count:
        log(f"  그 중 품목 미기재로 확인 필요한 건 {uncertain_count}건")

    enrich_with_detail(matches)
    log("상세정보(기초가격/입찰기간/개찰일시 등) 보강 완료")

    newly_resolved = []
    try:
        newly_resolved = update_historical_data(matches, config)
    except Exception as e:
        log(f"WARNING: 개찰결과 누적 갱신 실패: {e}")

    seen_before = dict(seen)  # snapshot for dashboard/email "NEW" marking
    # 신규 공고를 먼저(맨 위) 보여주고, 그다음 기존 공고를 마감순으로 보여준다.
    matches_sorted = sorted(
        matches,
        key=lambda r: (r.get("ETN_BID_ID") in seen_before, r.get("BID_END_DT", "")),
    )
    new_count = sum(1 for r in matches_sorted if r.get("ETN_BID_ID") not in seen_before)
    log(f"신규 공고 {new_count}건")
    if newly_resolved:
        log(f"방금 확정된 개찰 결과 {len(newly_resolved)}건")

    g2b_items = []
    try:
        g2b_items = g2b.collect(config, log) or []
    except Exception as e:
        log(f"WARNING: 나라장터 수집 실패: {e}")
    g2b_new_count = sum(1 for _, is_new in g2b_items if is_new)

    if new_count or newly_resolved or g2b_new_count:
        try:
            tagged = [(r, r.get("ETN_BID_ID") not in seen_before) for r in matches_sorted]
            send_email(tagged, new_count, config, newly_resolved, g2b_items)
            log(f"이메일 발송 완료 (신규 {new_count}건 · 나라장터 신규 {g2b_new_count}건 · 개찰결과 {len(newly_resolved)}건 · 전체 {len(matches_sorted)}건)")
        except Exception as e:
            log(f"ERROR: 이메일 발송 실패: {e}")

    today = datetime.now().strftime("%Y-%m-%d")
    for r in matches:
        bid_id = r.get("ETN_BID_ID")
        if bid_id and bid_id not in seen:
            seen[bid_id] = today

    # prune bids not seen again for 60+ days (closed/expired, keep file small)
    cutoff = datetime.now() - timedelta(days=60)
    current_ids = {r.get("ETN_BID_ID") for r in matches}
    pruned = {}
    for bid_id, first_seen in seen.items():
        if bid_id in current_ids:
            pruned[bid_id] = first_seen
        else:
            try:
                if datetime.strptime(first_seen, "%Y-%m-%d") > cutoff:
                    pruned[bid_id] = first_seen
            except Exception:
                pruned[bid_id] = first_seen
    seen = pruned

    save_seen(seen)
    write_dashboard(matches, seen_before, config)
    log(f"dashboard.html 갱신 완료 -> {DASHBOARD_PATH}")

    publish_to_github(config)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        log(f"FATAL ERROR: {e}")
        sys.exit(1)
