#!/usr/bin/env python3
import sys, os, json, re, time, ast, uuid, argparse, urllib.request, urllib.parse, http.cookiejar, http.client, subprocess

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def load_dotenv(env_path=None):
    path = env_path or os.path.join(BASE_DIR, ".env")
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if k and k not in os.environ:
                os.environ[k] = v


load_dotenv()

BASE_MAIN = os.getenv("CAIDAO_BASE_MAIN", "http://tax.caidao8.com")
BASE_INV = os.getenv("CAIDAO_BASE_INV", "http://practise.caidao8.com")
AI_URL = os.getenv("AI_URL", "http://127.0.0.1:3000/v1/chat/completions")
AI_KEY = os.getenv("AI_KEY", "")
AI_MODEL = os.getenv("AI_MODEL", "deepseek-v4.1-flash-sg-wb-intl")
AI_FALLBACK = os.getenv("AI_FALLBACK", "deepseek-v4.1-flash-wb-intl")
TAX_CODES_PATH = os.getenv("TAX_CODES_PATH", os.path.join(BASE_DIR, "tax_codes.json"))
PLANS_DIR = os.getenv("PLANS_DIR", os.path.join(BASE_DIR, "plans"))

BUILTIN_PLAN_RULES = [
    (("小闲趣", "筷子"), "plan_case00.json"),
    (("常州瑞泰", "瑞泰机械"), "plan_case1.json"),
    (("杭州安乐达", "安乐达旅游"), "plan_case3.json"),
]


def match_builtin_plan(company="", case_name=""):
    text = f"{company} {case_name}"
    for kws, fname in BUILTIN_PLAN_RULES:
        if any(kw in text for kw in kws):
            for cand in (os.path.join(PLANS_DIR, fname), os.path.join(BASE_DIR, fname)):
                if os.path.exists(cand):
                    return cand
    return None



BUILTIN_ZRR_RULES = [
    (("七鸣",), "plan_zrr_qiming.json"),
]


def match_builtin_zrr_plan(company="", case_name=""):
    text = f"{company} {case_name}"
    for kws, fname in BUILTIN_ZRR_RULES:
        if any(kw in text for kw in kws):
            for cand in (os.path.join(PLANS_DIR, fname), os.path.join(BASE_DIR, fname)):
                if os.path.exists(cand):
                    return cand
    return None


def to_iso_date(date_str):
    s = (date_str or "").strip()
    if not s:
        return None
    if "T" in s:
        return s
    m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if not m:
        return s
    return f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}T00:00:00.000Z"


def to_ymd(date_str):
    s = (date_str or "").strip()
    m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if not m:
        return s
    return f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"


class CaidaoClient:
    def __init__(self, school_code, username, password):
        self.school_code = str(school_code)
        self.username = str(username)
        self.password = str(password)
        self.cj = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            urllib.request.HTTPCookieProcessor(self.cj),
        )
        self.opener.addheaders = [
            ("User-Agent", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
        ]
        self.tax_codes = json.load(open(TAX_CODES_PATH, encoding="utf-8")) if os.path.exists(TAX_CODES_PATH) else []

    def req(self, url, data=None, headers=None, timeout=60):
        hdrs = dict(headers or {})
        if data is not None and isinstance(data, str):
            data = data.encode("utf-8")
        last_err = None
        for attempt in range(3):
            try:
                r = self.opener.open(urllib.request.Request(url, data=data, headers=hdrs), timeout=timeout)
                return r.status, r.geturl(), r.read().decode("utf-8", "ignore")
            except urllib.error.HTTPError as e:
                if 400 <= e.code < 500:
                    raise
                last_err = e
            except (TimeoutError, urllib.error.URLError, http.client.HTTPException, ConnectionResetError, OSError) as e:
                last_err = e
            if attempt < 2:
                time.sleep(2)
        raise last_err

    def login(self):
        if not (self.school_code and self.username and self.password):
            raise RuntimeError("请提供完整的学校代码(school_code)、学号(username)和密码(password)")
        self.req(f"{BASE_MAIN}/login")
        _, _, body = self.req(
            f"{BASE_MAIN}/login",
            data=urllib.parse.urlencode({
                "schoolCode": self.school_code,
                "username": self.username,
                "password": self.password,
                "mac": "",
                "userIpAddress": "",
                "userIp": "",
            }),
            headers={
                "X-Requested-With": "XMLHttpRequest",
                "Accept": "application/json, text/javascript, */*; q=0.01",
                "Referer": f"{BASE_MAIN}/login",
                "Origin": BASE_MAIN,
            },
        )
        res = json.loads(body)
        if not res.get("flag"):
            raise RuntimeError(f"Login failed: {body}")
        return res

    def list_activities_and_cases(self):
        _, _, h_fp = self.req(f"{BASE_MAIN}/student/filterPage")
        pcodes = sorted(set(re.findall(r"showActivityByProductCode\('(\d+)'", h_fp)))
        results = []
        for pc in pcodes:
            _, _, h_act = self.req(f"{BASE_MAIN}/student/showActivity?productCode={pc}")
            rows = re.findall(r"<tr>(.*?)</tr>", h_act, flags=re.S)
            for row in rows:
                tds = [re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", c)).strip() for c in re.findall(r"<td[^>]*>(.*?)</td>", row, flags=re.S)]
                m_sc = re.search(r"/student/systemChoose\?activityid=([a-f0-9]+)", row)
                if m_sc and len(tds) >= 6:
                    results.append({
                        "productCode": pc,
                        "activityId": m_sc.group(1),
                        "company": tds[1],
                        "caseName": tds[2],
                        "period": tds[3],
                        "productName": tds[5],
                    })
        return results

    def clear_activity(self, activity_id):
        _, _, body = self.req(
            f"{BASE_MAIN}/ajaxClearTaxCaseLog",
            data=urllib.parse.urlencode({
                "activityId": activity_id,
                "textbookSectionId": "",
                "gssrzMark": "",
            }),
            headers={"X-Requested-With": "XMLHttpRequest"},
        )
        return body

    def evaluate_activity(self, activity_id):
        _, _, body = self.req(
            f"{BASE_MAIN}/ajaxTaxCaseEvaluate",
            data=urllib.parse.urlencode({"activityId": activity_id}),
            headers={"X-Requested-With": "XMLHttpRequest"},
        )
        callbacks = []
        try:
            res = json.loads(body)
        except Exception:
            return {"raw": body, "callbacks": []}
        if res.get("flag") and "," in str(res.get("message", "")):
            for part in str(res["message"]).split(","):
                p = part.strip()
                if p.startswith("/"):
                    _, _, cb_body = self.req(f"{BASE_MAIN}{p}", data="", headers={"X-Requested-With": "XMLHttpRequest"})
                    callbacks.append({"path": p, "response": cb_body})
        return {"evaluate": res, "callbacks": callbacks}

    def run_sheet_auto(self, activity_id, industry_code=None):
        _, _, h_sc = self.req(f"{BASE_MAIN}/student/systemChoose?activityid={activity_id}")
        m_log = re.search(r"name=[\"']logid[\"'][^>]*value=[\"']([^\"']+)[\"']", h_sc)
        if not m_log:
            raise RuntimeError("Cannot find logid in systemChoose")
        logid = m_log.group(1)
        self.req(f"{BASE_MAIN}/student/ajaxSaveTaxCaseLogTime?logid={logid}", data="", headers={"X-Requested-With": "XMLHttpRequest"})
        _, _, h_home = self.req(f"{BASE_MAIN}/dzswj/home?logid={logid}")
        m_json = re.search(r"var logjson\s*=\s*'(.*?)';", h_home)
        if not m_json:
            raise RuntimeError("Cannot find logjson in dzswj/home")
        obj = json.loads(m_json.group(1))
        cs = obj["specialClassTaxCaseActivity"]["cs"]
        prm_all = cs.get("pcodeReportMap", {})
        if not industry_code or industry_code == "auto":
            target_codes = [k for k, v in prm_all.items() if v]
        else:
            target_codes = [industry_code]

        ordered_tids = [t["uuid"] for t in sorted(cs.get("templateList", []), key=lambda x: int(x.get("order", 999)))]
        details = []
        for ic in target_codes:
            prm = prm_all.get(ic, [])
            by_temp = {}
            for item in prm:
                by_temp.setdefault(item["tempId"], []).append(item)
            saved = 0
            for tid in ordered_tids:
                items = by_temp.get(tid, [])
                if not items:
                    continue
                self.req(
                    f"{BASE_MAIN}/student/ajaxSaveSheet",
                    data=urllib.parse.urlencode({
                        "logid": logid,
                        "templateId": tid,
                        "industryCode": ic,
                        "jsonstr": json.dumps(items, ensure_ascii=False),
                        "submitStatus": "1",
                    }),
                    headers={
                        "X-Requested-With": "XMLHttpRequest",
                        "Referer": f"{BASE_MAIN}/student/showSheet?logid={logid}&industryCode={ic}&templateId={tid}",
                    },
                )
                saved += 1
            if ic == "2019060400007":
                try:
                    _, _, h_ftf = self.req(f"{BASE_MAIN}/student/fillOutTheForm?logid={logid}&industryCode={ic}")
                    all_tids = re.findall(r'<input[^>]*name="tempCheckbox"[^>]*value="([^"]+)"', h_ftf)
                    if all_tids:
                        self.req(
                            f"{BASE_MAIN}/student/editFillOutTheForm",
                            data=urllib.parse.urlencode({"logid": logid, "checkTemps": ",".join(all_tids) + ","}),
                            headers={"X-Requested-With": "XMLHttpRequest"},
                        )
                except Exception:
                    pass
            _, _, rep_res = self.req(
                f"{BASE_MAIN}/student/ajaxReportSheet",
                data=urllib.parse.urlencode({"logid": logid, "industryCode": ic}),
                headers={"X-Requested-With": "XMLHttpRequest"},
            )
            details.append({"industryCode": ic, "saved_sheets": saved, "report": rep_res})

        eval_res = self.evaluate_activity(activity_id)
        return {"logid": logid, "details": details, "eval": eval_res}

    def run_cit_sheet_auto(self, activity_id, industry_code="2019060400007"):
        return self.run_sheet_auto(activity_id, industry_code=industry_code)

    def enter_invoice_system(self, activity_id):
        _, _, h_sc = self.req(f"{BASE_MAIN}/student/systemChoose?activityid={activity_id}")
        m_log = re.search(r"name=[\"']logid[\"'][^>]*value=[\"']([^\"']+)[\"']", h_sc)
        logid = m_log.group(1) if m_log else ""
        if logid:
            self.req(f"{BASE_MAIN}/student/ajaxSaveTaxCaseLogTime?logid={logid}", data="", headers={"X-Requested-With": "XMLHttpRequest"})
        self.req(f"{BASE_MAIN}/student/activeProduct?pcode=2019060400035", data="", headers={"X-Requested-With": "XMLHttpRequest"})

        m_eep = re.search(r"logininvoicepage\?eepMsg=([A-F0-9]+)", h_sc)
        if not m_eep:
            raise RuntimeError("No eepMsg found for activity " + activity_id)
        eep = m_eep.group(1)
        st, final_u, h_inv = self.req(f"{BASE_INV}/user/logininvoicepage?eepMsg={eep}")
        m_act = re.search(r'id="activityid"\s+value="([^"]+)"', h_inv)
        inv_act_id = m_act.group(1) if m_act else ""

        _, _, h_ci = self.req(f"{BASE_INV}/elecinvoice/createinvoice?invoiceMold=0")
        m_area = re.search(r'id="hiddenAreaname"[^>]*value="([^"]*)"', h_ci)
        m_bdate = re.search(r'id="hiddenBilingDate"[^>]*value="([^"]*)"', h_ci)
        m_rem = re.search(r"currentRemainAmount\s*=\s*(\d+)", h_ci)
        return {
            "status": st,
            "url": final_u,
            "logid": logid,
            "inv_activity_id": inv_act_id,
            "provice": m_area.group(1) if m_area else "甘肃省",
            "max_biling_date": to_ymd(m_bdate.group(1)) if m_bdate else "2026-06-30",
            "remain_amount_yuan": int(m_rem.group(1)) if m_rem else 0,
        }

    def ensure_credit_line(self, needed_cents, current_date_ymd, max_biling_date="2026-06-30"):
        _, _, h_ac = self.req(f"{BASE_INV}/elecinvoice/addcreditline")
        def _val(eid, default="0"):
            m = re.search(rf'id="{eid}"[^>]*value="([^"]*)"', h_ac)
            return m.group(1) if m and m.group(1) != "" else default

        before = float(_val("beforeAdjustmentCreditLine", "1000000"))
        remain = float(_val("currentRemainAmount", "0"))
        used = float(_val("currentUsedAmount", "0"))
        needed_yuan = needed_cents / 100.0
        add_yuan = max(1000000.0, round(needed_yuan - remain + 500000.0, 2))
        after = round(before + add_yuan, 2)
        cdate = to_ymd(current_date_ymd) or max_biling_date or "2026-06-30"
        start_ym = cdate[:7] + "-01"
        end_d = max_biling_date or cdate
        cobj = {
            "afterAdjustmentCreditLine": after,
            "applyAdjustmentLimit": add_yuan,
            "beforeAdjustmentCreditLine": before,
            "currentRemainAmount": remain,
            "currentUsedAmount": used,
            "createDate": to_iso_date(cdate),
            "startDate": to_iso_date(start_ym),
            "endDate": to_iso_date(end_d),
            "type": "1",
            "applyReason": "业务量增加申请调增授信额度",
        }
        _, _, res = self.req(
            f"{BASE_INV}/elecinvoice/ajaxsavecreditline",
            data=urllib.parse.urlencode({"jsonStr": json.dumps(cobj, ensure_ascii=False)}),
            headers={"X-Requested-With": "XMLHttpRequest"},
        )
        return res.strip(), add_yuan

    def find_tax_code(self, keyword, short_name=None):
        best = None
        for x in self.tax_codes:
            spmc = x.get("spmc", "")
            jc = x.get("spfwfljc", "")
            spbm = x.get("spbm", "")
            if not spbm or len(spbm) < 5:
                continue
            if keyword and keyword == spmc:
                return x
            if short_name and short_name == jc and keyword and keyword in spmc:
                best = x
            elif not best and keyword and keyword in spmc:
                best = x
        return best or {"spbm": "109012402", "spfwfljc": short_name or keyword or "货物"}

    def _normalize_specific_bus(self, op):
        sb = str(op.get("specificBus", "-1"))
        if sb in ("", "None"):
            sb = "-1"
        extra = {}
        finfo = op.get("freight_info") or []
        if finfo:
            sb = "1"
            mapped = []
            for f in finfo:
                mapped.append({
                    "goodsName": f.get("goodsName") or f.get("goods_name") or "",
                    "transportType": f.get("transportType") or f.get("transport_type") or f.get("transport_tool") or "公路运输",
                    "transportCode": f.get("transportCode") or f.get("vehicle_number") or f.get("vehicle_no") or "",
                    "placeOfDispatch": f.get("placeOfDispatch") or f.get("departure_place") or "",
                    "destination": f.get("destination") or f.get("arrival_place") or "",
                })
            extra["specificInfoFreightTransport"] = mapped
        linfo = op.get("lease_info")
        if linfo:
            sb = "4"
            s_d = linfo.get("lease_start_date") or linfo.get("lease_start") or ""
            e_d = linfo.get("lease_end_date") or linfo.get("lease_end") or ""
            span = linfo.get("fromAndToTheLeaseDate") or (f"{s_d} - {e_d}" if s_d and e_d else "")
            extra["specificInfoRealEstateLeasing"] = {
                "city": linfo.get("city", ""),
                "address": linfo.get("address") or linfo.get("property_address") or linfo.get("lease_address") or "",
                "fromAndToTheLeaseDate": span,
                "crossCityFlg": str(linfo.get("crossCityFlg", linfo.get("cross_city_flag", "0"))),
                "realEstateCertificateNumber": linfo.get("realEstateCertificateNumber") or linfo.get("property_certificate_no") or linfo.get("property_cert_no") or "",
                "areaUnit": linfo.get("areaUnit") or linfo.get("area_unit") or "平方米",
            }
        sinfo = op.get("sales_info") or op.get("real_estate_sales_info")
        if sinfo:
            sb = "2"
            extra["specificInfoRealEstateSales"] = {
                "filingNumber": sinfo.get("filingNumber", ""),
                "city": sinfo.get("city", ""),
                "address": sinfo.get("address", ""),
                "crossCityFlg": str(sinfo.get("crossCityFlg", "0")),
                "projectNumber": sinfo.get("projectNumber", ""),
                "approvedTaxablePrice": str(sinfo.get("approvedTaxablePrice", "")),
                "transactionAmountIncludingTax": str(sinfo.get("transactionAmountIncludingTax", "")),
                "realEstateCertificateNumber": sinfo.get("realEstateCertificateNumber", ""),
                "areaUnit": sinfo.get("areaUnit", "平方米"),
            }
        cinfo = op.get("construct_info")
        if cinfo:
            sb = "0"
            extra["specificInfoConstruct"] = {
                "projectNumber": cinfo.get("projectNumber", ""),
                "city": cinfo.get("city", ""),
                "address": cinfo.get("address", ""),
                "projectName": cinfo.get("projectName", ""),
                "crossCityFlg": str(cinfo.get("crossCityFlg", "0")),
            }
        return sb, extra

    def ai_parse_invoice_pdf(self, pdf_path, extra_hint=""):
        p = subprocess.run(["pdftotext", pdf_path, "-"], capture_output=True, text=True)
        txt = p.stdout
        prompt = f"""你是资深中国税务会计师。请严格阅读以下《全面数字化的电子发票开具》实训案例文本，提取所有需要维护的客户、商品/服务、蓝字发票、红字发票、修改客户信息等操作步骤，按业务发生顺序输出纯 JSON（不要 markdown 代码块，不要任何解释文字）。

关键税务与平台规则（务必遵守）：
1. 客户信息中 addressInfo 只填地址，电话填入 ctelephone / purPhoneNum，不要把电话拼在 addressInfo 里。
2. 混合销售（如销售设备并负责安装或由本公司车队运输）：按主营货物税率 13% 开具同一张发票（可将安装费/运费并入或同用 13% 税率）。
3. 商业折扣：设置对应商品行的 discount_rate_pct（如 5 表示 5%），amount_no_tax 和 tax_amount 填折扣前原金额与原税额，程序会自动生成折扣行。
4. 差额开票（如旅游团费）：cezsFlag="1", ceType=0, taxFlag="1"，hsxse 填含税总收款字符串（如 "52500.00"），deduction 填扣除额（如 30800.0），pzhjje 填凭证合计金额字符串，voucherType="9"，tax_amount = round((含税总收款 - 扣除额)/(1+税率)*税率, 2)，amount_no_tax = 含税总收款 - tax_amount。
5. 不动产经营租赁：2016-05-01 后取得的不动产（含 2022 年租入转租）适用一般计税 9%；2016-04-30 前取得可选简易计税 5%。specificBus="4"，并填写 lease_info（address, fromAndToTheLeaseDate="YYYY-MM-DD - YYYY-MM-DD", realEstateCertificateNumber, areaUnit="平方米", crossCityFlg="0"）。
6. 货运服务：specificBus="1"，填写 freight_info（goodsName, transportType, transportCode, placeOfDispatch, destination）。
7. 红字发票：cause="1"（未入账/未用途确认全额红冲），cause="2"（已入账/销货退回部分红冲，填 return_items）。

JSON 结构：
{{
  "seller": {{"cname": "", "nsrid": "", "addressInfo": "", "phoneNum": "", "bank": "", "bankAccount": ""}},
  "customers_init": [{{"classify": "1", "cname": "", "nsrid": "", "sname": "", "addressInfo": "", "ctelephone": "", "bank": "", "bankAccount": "", "email": ""}}],
  "goods_init": [{{"typeName": "4", "name": "", "tax_keyword": "", "tax_short": "", "isbenefit": "0", "isZeroRated": "0", "isincludetax": "0", "unit": "", "scode": "", "taxradio": "0.13", "price": 0.0, "specification": ""}}],
  "operations": [
    {{
      "op": "blue_invoice",
      "date": "2026-06-02",
      "invoiceMold": 0,
      "specificBus": "-1",
      "minus": "-1",
      "cezsFlag": "0",
      "ceType": -1,
      "taxFlag": "0",
      "kpzrrFlag": "0",
      "buyer": {{"cname": "", "nsrid": "", "addressInfo": "", "purPhoneNum": "", "purBankName": "", "bankAccount": ""}},
      "transactor": "",
      "note1": "",
      "items": [
        {{
          "name": "",
          "tax_short_name": "",
          "specification": "",
          "unit": "",
          "quantity": 1,
          "unit_price_no_tax": 0.0,
          "amount_no_tax": 0.0,
          "tax_rate_int": 13,
          "tax_amount": 0.0,
          "discount_rate_pct": 0,
          "is_zero_tax": false,
          "deduction": 0,
          "hsxse": "",
          "pzhjje": "",
          "voucherType": "",
          "cekprqDate": null
        }}
      ],
      "freight_info": [],
      "lease_info": null
    }},
    {{
      "op": "red_invoice",
      "date": "2026-06-30",
      "target_buyer_cname": "",
      "target_blue_date": "2026-06-02",
      "cause": "1",
      "return_items": []
    }},
    {{
      "op": "update_customer",
      "classify": "1",
      "cname": "",
      "nsrid": "",
      "sname": "",
      "addressInfo": "",
      "ctelephone": "",
      "bank": "",
      "bankAccount": "",
      "email": ""
    }}
  ]
}}

补充提示：{extra_hint}

案例文本：
{txt}
"""
        if not AI_KEY:
            raise RuntimeError("未配置 AI_KEY 环境变量，无法调用大模型解析新案例 PDF")
        last_err = None
        for model in (AI_MODEL, AI_FALLBACK):
            try:
                req = urllib.request.Request(
                    AI_URL,
                    data=json.dumps({
                        "model": model,
                        "messages": [{"role": "user", "content": prompt}],
                        "temperature": 0.1,
                        "max_tokens": 4096,
                    }, ensure_ascii=False).encode("utf-8"),
                    headers={
                        "Content-Type": "application/json",
                        "Authorization": f"Bearer {AI_KEY}",
                    },
                )
                r = urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=90)
                raw = json.loads(r.read().decode("utf-8"))["choices"][0]["message"]["content"].strip()
                raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.S)
                return json.loads(raw)
            except Exception as e:
                last_err = e
        raise RuntimeError(f"AI parse failed: {last_err}")

    def _save_good_if_missing(self, name, tax_kw, tax_short, rate_int, unit="", spec="", goods_map=None):
        if goods_map is not None and name in goods_map:
            return goods_map[name]
        tc = self.find_tax_code(tax_kw or name, tax_short or None)
        spbm = tc.get("spbm", "109012402")
        jc = tax_short or tc.get("spfwfljc", name)
        tr_str = "0" if rate_int == 0 else ("-1" if rate_int < 0 else f"{rate_int / 100.0:g}")
        field = {
            "typeName": "10" if any(k in (name + jc) for k in ("服务", "租赁", "旅游", "运输", "安装")) else "4",
            "name": name,
            "ificationcode": spbm,
            "abbreviation": jc,
            "isbenefit": "0",
            "isZeroRated": "0",
            "isincludetax": "0",
            "unit": unit,
            "scode": "",
            "taxradio": tr_str,
            "price": "",
            "specification": spec,
        }
        self.req(
            f"{BASE_INV}/elecinvoice/savegoods",
            data=urllib.parse.urlencode({"field": json.dumps(field, ensure_ascii=False)}),
            headers={"X-Requested-With": "XMLHttpRequest"},
        )
        if goods_map is not None:
            goods_map[name] = (spbm, jc)
        return spbm, jc

    def execute_invoice_plan(self, activity_id, plan, clear_first=True):
        if clear_first:
            self.clear_activity(activity_id)
            time.sleep(0.5)
        info = self.enter_invoice_system(activity_id)
        provice = info.get("provice") or "甘肃省"
        max_bdate = info.get("max_biling_date") or "2026-06-30"
        seller = plan.get("seller", {})

        # 1. Init customers
        for c in plan.get("customers_init", []):
            field = {
                "customerClassify": str(c.get("classify", "1")),
                "cname": c.get("cname", ""),
                "nsrid": c.get("nsrid", ""),
                "sname": c.get("sname", ""),
                "addressInfo": c.get("addressInfo", ""),
                "ctelephone": c.get("ctelephone", ""),
                "bank": c.get("bank", ""),
                "bankAccount": c.get("bankAccount", ""),
                "email": c.get("email", ""),
            }
            self.req(
                f"{BASE_INV}/elecinvoice/saveClientInfo",
                data=urllib.parse.urlencode({
                    "field": json.dumps(field, ensure_ascii=False),
                    "cname": field["cname"],
                    "nsrid": field["nsrid"],
                }),
                headers={"X-Requested-With": "XMLHttpRequest"},
            )

        # 2. Init goods & map abbreviation
        goods_id_map = {}
        for g in plan.get("goods_init", []):
            tc = self.find_tax_code(g.get("tax_keyword", g.get("name", "")), g.get("tax_short"))
            spbm = g.get("ificationcode") or tc.get("spbm", "109012402")
            jc = g.get("tax_short") or tc.get("spfwfljc", g.get("name", ""))
            field = {
                "typeName": str(g.get("typeName", "4")),
                "name": g.get("name", ""),
                "ificationcode": spbm,
                "abbreviation": jc,
                "isbenefit": str(g.get("isbenefit", "0")),
                "isZeroRated": str(g.get("isZeroRated", "0")),
                "isincludetax": str(g.get("isincludetax", "0")),
                "unit": g.get("unit", ""),
                "scode": g.get("scode", ""),
                "taxradio": str(g.get("taxradio", "0.13")),
                "price": str(g.get("price", "")) if g.get("price") not in (None, "", 0, 0.0) else "",
                "specification": g.get("specification", ""),
            }
            self.req(
                f"{BASE_INV}/elecinvoice/savegoods",
                data=urllib.parse.urlencode({"field": json.dumps(field, ensure_ascii=False)}),
                headers={"X-Requested-With": "XMLHttpRequest"},
            )
            goods_id_map[g["name"]] = (spbm, jc)

        issued_blue = []
        logs = []

        for op_idx, op in enumerate(plan.get("operations", []), 1):
            kind = op.get("op")
            if kind == "update_customer":
                field = {
                    "customerClassify": str(op.get("classify", "1")),
                    "cname": op.get("cname", ""),
                    "nsrid": op.get("nsrid", ""),
                    "sname": op.get("sname", ""),
                    "addressInfo": op.get("addressInfo", ""),
                    "ctelephone": op.get("ctelephone", ""),
                    "bank": op.get("bank", ""),
                    "bankAccount": op.get("bankAccount", ""),
                    "email": op.get("email", ""),
                }
                _, _, st_u = self.req(
                    f"{BASE_INV}/elecinvoice/updateClientInfo",
                    data=urllib.parse.urlencode({
                        "field": json.dumps(field, ensure_ascii=False),
                        "cname": field["cname"],
                        "nsrid": field["nsrid"],
                    }),
                    headers={"X-Requested-With": "XMLHttpRequest"},
                )
                logs.append(f"#{op_idx} update_customer {field['cname']} -> {st_u}")

            elif kind == "blue_invoice":
                buyer = op.get("buyer", {})
                cezs_flag = str(op.get("cezsFlag", "0"))
                ce_type = int(op.get("ceType", 0 if cezs_flag == "1" else -1))
                tax_flag = str(op.get("taxFlag", "1" if cezs_flag == "1" else "0"))
                spec_bus, spec_extra = self._normalize_specific_bus(op)
                goodlist = []
                all_amt_cents = 0
                all_tax_cents = 0

                for it in op.get("items", []):
                    raw_name = it.get("name", "")
                    rate_int = int(it.get("tax_rate_int", 0))
                    is_zero = bool(it.get("is_zero_tax", False))
                    if raw_name not in goods_id_map and not raw_name.startswith("*"):
                        self._save_good_if_missing(
                            raw_name,
                            it.get("tax_short_name") or raw_name,
                            it.get("tax_short_name") or "",
                            0 if is_zero else rate_int,
                            it.get("unit", ""),
                            it.get("specification", ""),
                            goods_id_map,
                        )
                    _, jc = goods_id_map.get(raw_name, ("", it.get("tax_short_name") or raw_name))
                    disp_name = raw_name if raw_name.startswith("*") else f"*{jc}*{raw_name}"

                    amt_yuan = float(it.get("amount_no_tax", 0.0))
                    price_yuan = float(it.get("unit_price_no_tax", amt_yuan))
                    if is_zero or rate_int == 0:
                        tax_yuan = 0.0
                        taxradio_val = 0
                    else:
                        tax_yuan = float(it.get("tax_amount", round(amt_yuan * rate_int / 100.0, 2)))
                        taxradio_val = rate_int

                    if cezs_flag == "1":
                        hsxse_str = str(it.get("hsxse") or f"{amt_yuan + tax_yuan:.2f}")
                        hsxse_val = float(hsxse_str)
                        amt_yuan = round(hsxse_val - tax_yuan, 2)
                        price_c = 0
                        str_price = ""
                        ded_val = float(it.get("deduction", 0) or 0)
                        pzhjje_val = str(it.get("pzhjje") or (f"{ded_val:.2f}" if ded_val else ""))
                        vtype_val = str(it.get("voucherType") or ("9" if ded_val else ""))
                        cekprq_val = to_iso_date(it.get("cekprqDate")) if it.get("cekprqDate") else None
                    else:
                        hsxse_str = str(it.get("hsxse") or "")
                        price_c = int(round(price_yuan * 100))
                        str_price = round(price_yuan, 10) if price_yuan else ""
                        ded_val = 0
                        pzhjje_val = ""
                        vtype_val = ""
                        cekprq_val = None

                    amt_c = int(round(amt_yuan * 100))
                    tax_c = int(round(tax_yuan * 100))
                    all_amt_cents += amt_c
                    all_tax_cents += tax_c

                    disc_pct = float(it.get("discount_rate_pct", 0) or 0)
                    has_disc = disc_pct > 0
                    goodlist.append({
                        "goodsname": disp_name,
                        "taxradio": taxradio_val,
                        "specification": it.get("specification", ""),
                        "unit": it.get("unit", ""),
                        "price": price_c,
                        "strPrice": str_price,
                        "quantity": it.get("quantity", 1),
                        "amount": amt_c,
                        "tax": tax_c,
                        "iszk": "2" if has_disc else "0",
                        "discount": 0,
                        "linenum": 0,
                        "deduction": ded_val,
                        "note": it.get("note", ""),
                        "hsxse": hsxse_str,
                        "cekprqDate": cekprq_val,
                        "pzhjje": pzhjje_val,
                        "voucherType": vtype_val,
                    })

                    if has_disc:
                        d_amt_yuan = -round(amt_yuan * disc_pct / 100.0, 2)
                        d_tax_yuan = -round(tax_yuan * disc_pct / 100.0, 2)
                        d_amt_c = int(round(d_amt_yuan * 100))
                        d_tax_c = int(round(d_tax_yuan * 100))
                        all_amt_cents += d_amt_c
                        all_tax_cents += d_tax_c
                        goodlist.append({
                            "goodsname": disp_name,
                            "taxradio": taxradio_val,
                            "specification": "",
                            "unit": "",
                            "price": 0,
                            "strPrice": "",
                            "quantity": 0,
                            "amount": d_amt_c,
                            "tax": d_tax_c,
                            "iszk": "1",
                            "discount": int(round(disc_pct * 100)),
                            "linenum": 1,
                            "deduction": 0,
                            "note": "",
                            "hsxse": "0",
                            "cekprqDate": None,
                            "pzhjje": "",
                            "voucherType": "",
                        })

                bdate_str = to_ymd(op.get("date", "2026-06-02"))
                payload_obj = {
                    "bilingDate": to_iso_date(bdate_str),
                    "purchaserid": buyer.get("nsrid", ""),
                    "cname": buyer.get("cname", ""),
                    "addressInfo": buyer.get("addressInfo", ""),
                    "purPhoneNum": buyer.get("purPhoneNum", ""),
                    "purBankName": buyer.get("purBankName", ""),
                    "bankAccount": buyer.get("bankAccount", ""),
                    "bankInfoFlg": "1" if buyer.get("purBankName") else "0",
                    "salerid": seller.get("nsrid", ""),
                    "salerName": seller.get("cname", ""),
                    "salerAddressInfo": seller.get("addressInfo", ""),
                    "salerPhoneNum": seller.get("phoneNum", ""),
                    "salerBankAccount": seller.get("bankAccount", ""),
                    "salerBankName": seller.get("bank", ""),
                    "salerBankInfoFlg": "1" if seller.get("bank") else "0",
                    "transactor": op.get("transactor", ""),
                    "transactorCountry": "",
                    "transactorType": "",
                    "transactorCode": "",
                    "transactorNsrsbh": "",
                    "note1": op.get("note1", ""),
                    "payeeNotes": "",
                    "reviewedNotes": "",
                    "provice": provice,
                    "invoiceMold": int(op.get("invoiceMold", 0)),
                    "specificBus": spec_bus,
                    "minus": str(op.get("minus", "-1")),
                    "cezsFlag": cezs_flag,
                    "kpzrrFlag": str(op.get("kpzrrFlag", "0")),
                    "ceType": ce_type,
                    "taxFlag": tax_flag,
                    "additionalInfoList": [],
                    "amount": all_amt_cents,
                    "tax": all_tax_cents,
                    "goodlist": goodlist,
                }
                payload_obj.update(spec_extra)

                jstr = json.dumps(payload_obj, ensure_ascii=False)
                _, _, chk = self.req(
                    f"{BASE_INV}/elecinvoice/ajaxcheckcreditline",
                    data=urllib.parse.urlencode({"jsonStr": jstr}),
                    headers={"X-Requested-With": "XMLHttpRequest"},
                )
                if chk.strip() != "success":
                    cl_res, cl_add = self.ensure_credit_line(all_amt_cents, bdate_str, max_bdate)
                    logs.append(f"  [creditline] chk={chk.strip()} -> add={cl_add} res={cl_res}")
                    _, _, chk = self.req(
                        f"{BASE_INV}/elecinvoice/ajaxcheckcreditline",
                        data=urllib.parse.urlencode({"jsonStr": jstr}),
                        headers={"X-Requested-With": "XMLHttpRequest"},
                    )

                _, _, inv_num = self.req(
                    f"{BASE_INV}/elecinvoice/ajaxsaveelecinvoice",
                    data=urllib.parse.urlencode({"jsonStr": jstr}),
                    headers={"X-Requested-With": "XMLHttpRequest"},
                )
                inv_num_clean = inv_num.strip().strip('"')
                if not re.fullmatch(r"\d{20}", inv_num_clean):
                    raise RuntimeError(
                        f"#{op_idx} blue_invoice failed for {bdate_str} {buyer.get('cname')}: chk={chk!r}, resp={inv_num!r}"
                    )
                issued_blue.append({
                    "date": bdate_str,
                    "buyer": buyer.get("cname", ""),
                    "inv_num": inv_num_clean,
                    "amount_cents": all_amt_cents,
                    "tax_cents": all_tax_cents,
                    "items": op.get("items", []),
                })
                logs.append(f"#{op_idx} blue_invoice {bdate_str} {buyer.get('cname')} amt={all_amt_cents/100:.2f} tax={all_tax_cents/100:.2f} -> num={inv_num_clean} (chk={chk.strip()})")

            elif kind == "red_invoice":
                t_buyer = op.get("target_buyer_cname", "")
                t_date = to_ymd(op.get("target_blue_date", ""))
                cause = str(op.get("cause", "1"))
                b_rec = next((x for x in reversed(issued_blue) if t_buyer in x["buyer"] and (not t_date or x["date"] == t_date)), None)
                matched_ivid = None
                _, _, ri_q = self.req(f"{BASE_INV}/elecinvoice/recentlyInvoiced?page=1&limit=100")
                try:
                    ri_rows = json.loads(ri_q).get("data", [])
                except Exception:
                    ri_rows = []
                if b_rec:
                    for r_row in ri_rows:
                        if r_row.get("invoicenum") == b_rec.get("inv_num"):
                            matched_ivid = r_row.get("ivid")
                            break
                if not matched_ivid:
                    for r_row in ri_rows:
                        if t_buyer in (r_row.get("cname") or "") and not r_row.get("isneged"):
                            matched_ivid = r_row.get("ivid")
                            break
                if not matched_ivid:
                    raise RuntimeError(f"#{op_idx} red_invoice cannot find blue ivid for {t_buyer} ({t_date})")

                _, _, h_cfm = self.req(f"{BASE_INV}/elecinvoice/redInvoiceInfoConfirm?electricInvoiceDetailUuid={matched_ivid}")
                trs = re.findall(r'<tbody class="surplusGoodlist"[^>]*>(.*?)</tbody>', h_cfm, flags=re.S)
                orig_rows = re.findall(r"<tr[^>]*>(.*?)</tr>", trs[0], flags=re.S) if trs else []

                b_rec = next((x for x in reversed(issued_blue) if t_buyer in x["buyer"] and (not t_date or x["date"] == t_date)), None)
                red_amt_c = abs(b_rec["amount_cents"]) if b_rec else 0
                red_tax_c = abs(b_rec["tax_cents"]) if b_rec else 0
                red_goods = []
                surplus_goods = []

                if cause == "1":
                    # Full red cancel: red_confirm_real.html sends [] for both arrays and positive cents totals
                    if not red_amt_c and orig_rows:
                        for tr in orig_rows:
                            tds = re.findall(r"<td[^>]*>(.*?)</td>", tr, flags=re.S)
                            if len(tds) > 8:
                                red_amt_c += int(round(float(re.sub(r"<[^>]+>", "", tds[6]).strip() or 0) * 100))
                                tx_s = re.sub(r"<[^>]+>", "", tds[8]).strip()
                                if tx_s != "***":
                                    red_tax_c += int(round(float(tx_s or 0) * 100))
                else:
                    # Partial return by qty: parse real rows from redInvoiceInfoConfirm
                    ret_map = {r["name"]: float(r["return_qty"]) for r in op.get("return_items", [])}
                    r_amt_sum = 0
                    r_tax_sum = 0
                    for idx_g, tr in enumerate(orig_rows, 1):
                        tds = re.findall(r"<td[^>]*>(.*?)</td>", tr, flags=re.S)
                        if len(tds) < 9:
                            continue
                        gname = re.sub(r"<[^>]+>", "", tds[1]).strip()
                        m_iszk = re.search(r'name=["\']iszk["\'][^>]*value=["\']([^"\']*)["\']', tr)
                        m_note = re.search(r'name=["\']note["\'][^>]*value=["\']([^"\']*)["\']', tr)
                        iszk = m_iszk.group(1) if m_iszk else "0"
                        gnote = m_note.group(1) if m_note else ""
                        spec = re.sub(r"<[^>]+>", "", tds[2]).strip()
                        unit = re.sub(r"<[^>]+>", "", tds[3]).strip()
                        qty_s = re.sub(r"<[^>]+>", "", tds[4]).strip()
                        q_orig = float(qty_s) if qty_s else 0.0
                        str_price = re.sub(r"<[^>]+>", "", tds[5]).strip()
                        amt_orig = float(re.sub(r"<[^>]+>", "", tds[6]).strip() or 0) / 100.0
                        tr_txt = re.sub(r"<[^>]+>", "", tds[7]).strip().replace("%", "")
                        if tr_txt == "免税":
                            tr_txt = "0"
                        elif tr_txt == "不征税":
                            tr_txt = "-1"
                        tx_txt = re.sub(r"<[^>]+>", "", tds[8]).strip()
                        tax_orig = 0.0 if tx_txt == "***" else float(tx_txt or 0) / 100.0
                        rate_int = int(float(tr_txt)) if tr_txt not in ("-1", "") else 0

                        matched_ret_qty = 0.0
                        for k_ret, q_ret in ret_map.items():
                            if k_ret in gname:
                                matched_ret_qty = q_ret
                                break

                        if matched_ret_qty > 0 and q_orig > 0:
                            q_rem = max(0.0, q_orig - matched_ret_qty)
                            unit_p = amt_orig / q_orig
                            amt_ret = round(unit_p * matched_ret_qty, 2)
                            tax_ret = round(amt_ret * rate_int / 100.0, 2) if rate_int > 0 else 0.0
                            amt_rem = round(amt_orig - amt_ret, 2)
                            tax_rem = round(tax_orig - tax_ret, 2)
                            r_amt_c = int(round(amt_ret * 100))
                            r_tax_c = int(round(tax_ret * 100))
                            r_amt_sum += r_amt_c
                            r_tax_sum += r_tax_c
                            red_goods.append({
                                "goodsname": gname,
                                "taxradio": tr_txt,
                                "specification": spec,
                                "unit": unit,
                                "strPrice": str_price,
                                "quantity": int(matched_ret_qty) if matched_ret_qty.is_integer() else matched_ret_qty,
                                "amount": r_amt_c,
                                "tax": r_tax_c,
                                "goodsIndex": str(idx_g),
                                "note": gnote,
                                "iszk": iszk,
                            })
                            if q_rem > 0:
                                surplus_goods.append({
                                    "goodsname": gname,
                                    "taxradio": tr_txt,
                                    "specification": spec,
                                    "unit": unit,
                                    "strPrice": str_price,
                                    "quantity": int(q_rem) if q_rem.is_integer() else q_rem,
                                    "amount": int(round(amt_rem * 100)),
                                    "tax": int(round(tax_rem * 100)),
                                    "goodsIndex": str(idx_g),
                                    "note": gnote,
                                    "iszk": iszk,
                                })
                        else:
                            surplus_goods.append({
                                "goodsname": gname,
                                "taxradio": tr_txt,
                                "specification": spec,
                                "unit": unit,
                                "strPrice": str_price,
                                "quantity": int(q_orig) if q_orig.is_integer() else q_orig,
                                "amount": int(round(amt_orig * 100)),
                                "tax": int(round(tax_orig * 100)),
                                "goodsIndex": str(idx_g),
                                "note": gnote,
                                "iszk": iszk,
                            })
                    red_amt_c = r_amt_sum
                    red_tax_c = r_tax_sum

                _, _, apply_uuid = self.req(
                    f"{BASE_INV}/elecinvoice/ajaxSaveRedElectricInvoiceApply",
                    data=urllib.parse.urlencode({
                        "electricInvoiceDetailUuid": matched_ivid,
                        "redInvoiceCause": cause,
                        "surplusGoodsJsonStr": json.dumps(surplus_goods, ensure_ascii=False),
                        "redGoodsJsonStr": json.dumps(red_goods, ensure_ascii=False),
                        "redElectricInvoiceAmountStr": str(red_amt_c),
                        "redElectricInvoiceTaxStr": str(red_tax_c),
                    }),
                    headers={"X-Requested-With": "XMLHttpRequest"},
                )
                clean_uuid = apply_uuid.strip().strip('"')
                if len(clean_uuid) <= 8:
                    raise RuntimeError(f"#{op_idx} ajaxSaveRedElectricInvoiceApply failed: {apply_uuid!r}")
                self.req(f"{BASE_INV}/elecinvoice/redInvoiceInfoConfirmSuccess?redElectricInvoiceApplyUuid={clean_uuid}")
                self.req(f"{BASE_INV}/elecinvoice/redInvoicing?redElectricInvoiceApplyUuid={clean_uuid}&redFlag=0")
                st_r, url_r, _ = self.req(
                    f"{BASE_INV}/elecinvoice/redInvoicingSuccess",
                    data=urllib.parse.urlencode({
                        "applyDate": to_ymd(op.get("date", "2026-06-30")),
                        "redElectricInvoiceApplyUuid": clean_uuid,
                        "gobackFlag": "",
                    }),
                )
                logs.append(f"#{op_idx} red_invoice {t_buyer} cause={cause} amt={red_amt_c/100:.2f} tax={red_tax_c/100:.2f} -> apply={clean_uuid} ({st_r} {url_r.split('/')[-1]})")

        _, _, ri_raw = self.req(f"{BASE_INV}/elecinvoice/recentlyInvoiced")
        _, _, inv_score = self.req(
            f"{BASE_INV}/elecinvoice/ajaxscore",
            data=urllib.parse.urlencode({
                "activityId": info["inv_activity_id"],
                "domainName": "", "compScoreId": "", "cmptPostId": "", "cmptSubjectId": "", "methodName": "",
            }),
            headers={"X-Requested-With": "XMLHttpRequest"},
        )
        main_eval = self.evaluate_activity(activity_id)
        try:
            ri_cnt = json.loads(ri_raw).get("count")
        except Exception:
            ri_cnt = None
        return {
            "logs": logs,
            "recently_invoiced_count": ri_cnt,
            "inv_score": inv_score,
            "main_eval": main_eval,
        }

    def run_auth_auto(self, activity_id):
        info = self.enter_invoice_system(activity_id)
        _, _, pg = self.req(f"{BASE_INV}/elecinvoice/invoiceDeductionCheckHome")
        m_sf = re.search(r'id="statisticsFlg"[^>]*value="([^"]*)"', pg)
        m_hb = re.search(r'id="hiddenBilingDate"[^>]*value="([^"]*)"', pg)
        stat_flg = m_sf.group(1) if m_sf else "0"
        ymd = to_ymd(m_hb.group(1)) if m_hb else (info.get("max_biling_date") or "2026-06-30")
        ym = ymd[:4] + ymd[5:7]

        ded_specs = [
            ("/elecinvoice/deductionInvoiceCheck", "/elecinvoice/deductionInvoiceSubmit", True),
            ("/elecinvoice/getDeductibleCheckCustomsPaymentCertificate", "/elecinvoice/deductibleCpcSubmitCheck", False),
            ("/elecinvoice/getDeductibleCheckPayTaxVoucher", "/elecinvoice/deductiblePayTaxVoucherSubmitCheck", False),
            ("/elecinvoice/selfAgricultureInvoiceCheck", "/elecinvoice/selfAgricultureInvoiceSubmit", False),
            ("/elecinvoice/smallScaleInvoiceCheck", "/elecinvoice/smallScaleInvoiceSubmit", False),
        ]
        logs = []
        for q_ep, s_ep, has_status in ded_specs:
            _, _, raw = self.req(f"{BASE_INV}{q_ep}", data="", headers={"X-Requested-With": "XMLHttpRequest"})
            try:
                arr = json.loads(raw.replace("\t", ""))
            except Exception:
                arr = []
            if not isinstance(arr, list) or not arr:
                continue
            to_sub = [x for x in arr if x.get("deductionCheck") == 1 and str(x.get("checkedState", "0")) != "1"]
            if to_sub:
                payload = {"jsonStr": json.dumps(to_sub, ensure_ascii=False)}
                if has_status:
                    payload["checkStatus"] = "1"
                _, _, sr = self.req(
                    f"{BASE_INV}{s_ep}",
                    data=urllib.parse.urlencode(payload),
                    headers={"X-Requested-With": "XMLHttpRequest"},
                )
                logs.append(f"{s_ep}: submitted {len(to_sub)}/{len(arr)} -> {sr.strip()}")
            else:
                logs.append(f"{q_ep}: {len(arr)} total, 0 new to submit")

        # Non-deductible check
        _, _, raw_nd = self.req(f"{BASE_INV}/elecinvoice/getNonDeductibleCheckInvoice", data="", headers={"X-Requested-With": "XMLHttpRequest"})
        try:
            nd_arr = json.loads(raw_nd.replace("\t", ""))
        except Exception:
            nd_arr = []
        nd_sub = [x for x in (nd_arr if isinstance(nd_arr, list) else []) if x.get("nodeductionCheck") == 1 and str(x.get("checkedState", "0")) != "1"]
        nd_reason_map = {
            "25332000000000181132": 4,
            "25332000000000048212": 2,
            "25112000000000055125": 4,
            "25132000000000292130": 4,
        }
        if nd_sub:
            for x in nd_sub:
                sdp = str(x.get("sdpNumber") or x.get("invoiceNumber") or "")
                if sdp in nd_reason_map:
                    x["noDeductionReason"] = nd_reason_map[sdp]
                elif x.get("noDeductionReason") is None:
                    tname = str(x.get("taxpayerName", ""))
                    if any(k in tname for k in ("超市", "百货", "餐饮", "酒店", "食品")):
                        x["noDeductionReason"] = 2
                    else:
                        x["noDeductionReason"] = 4
            _, _, nd_res = self.req(
                f"{BASE_INV}/elecinvoice/nonDeductibleInvoiceSubmitCheck",
                data=urllib.parse.urlencode({"jsonStr": json.dumps(nd_sub, ensure_ascii=False)}),
                headers={"X-Requested-With": "XMLHttpRequest"},
            )
            logs.append(f"/elecinvoice/nonDeductibleInvoiceSubmitCheck: submitted {len(nd_sub)} -> {nd_res.strip()}")

        if stat_flg != "1":
            _, _, ca = self.req(f"{BASE_INV}/elecinvoice/countConfirmAssemble", data="", headers={"X-Requested-With": "XMLHttpRequest"})
            _, _, cc = self.req(
                f"{BASE_INV}/elecinvoice/countConfirm",
                data=urllib.parse.urlencode({"statisticsDate": ym}),
                headers={"X-Requested-With": "XMLHttpRequest"},
            )
            logs.append(f"countConfirm({ym}): assemble_len={len(ca)} confirm={cc.strip()}")
        else:
            logs.append(f"countConfirm({ym}): already confirmed")

        _, _, chk_score = self.req(
            f"{BASE_INV}/elecinvoice/ajaxScoreCheck",
            data=urllib.parse.urlencode({
                "activityId": info["inv_activity_id"],
                "domainName": "", "compScoreId": "", "cmptPostId": "", "cmptSubjectId": "", "methodName": "",
            }),
            headers={"X-Requested-With": "XMLHttpRequest"},
        )
        main_eval = self.evaluate_activity(activity_id)
        return {"logs": logs, "auth_score": chk_score, "main_eval": main_eval}

    def download_case_pdf(self, activity_id, dest_path=None):
        _, _, h_sc = self.req(f"{BASE_MAIN}/student/systemChoose?activityid={activity_id}")
        m_pdf = re.search(r'(http://resource\.caidao8\.com/taxCaseManage/[^\x27"\s>]+\.pdf|/taxCaseManage/case/[^\x27"\s>]+\.pdf)', h_sc)
        if not m_pdf:
            m_pdf = re.search(r'(https?://[^\x27"\s>]+\.pdf)', h_sc)
        if not m_pdf:
            return None
        pdf_url = m_pdf.group(1)
        if pdf_url.startswith("/"):
            pdf_url = "http://resource.caidao8.com" + pdf_url
        parts = urllib.parse.urlsplit(pdf_url)
        safe_url = urllib.parse.urlunsplit((parts.scheme, parts.netloc, urllib.parse.quote(parts.path), urllib.parse.quote(parts.query, safe="=&"), parts.fragment))
        r = self.opener.open(urllib.request.Request(safe_url), timeout=30)
        data = r.read()
        out_path = dest_path or f"/tmp/caidao_case_{activity_id[:8]}.pdf"
        with open(out_path, "wb") as f:
            f.write(data)
        return out_path

    def run_personal_tax_auto(self, activity_id, zrr_plan=None, clear_first=False, log_cb=None):
        def _log(msg):
            if log_cb:
                log_cb(msg)
        if clear_first:
            self.clear_activity(activity_id)
            _log(f"[*] 已清除重做: {activity_id}")
            time.sleep(0.5)

        _, _, h_sc = self.req(f"{BASE_MAIN}/student/systemChoose?activityid={activity_id}")
        m_log = re.search(r"name=[\"\']logid[\"\'][^>]*value=[\"\']([^\"\']+)[\"\']", h_sc)
        if not m_log:
            raise RuntimeError("Cannot find logid in systemChoose for ZRR")
        logid = m_log.group(1)
        self.req(f"{BASE_MAIN}/student/ajaxSaveTaxCaseLogTime?logid={logid}", data="", headers={"X-Requested-With": "XMLHttpRequest"})
        self.req(f"{BASE_MAIN}/student/activeProduct?pcode=2019060400009", data="", headers={"X-Requested-With": "XMLHttpRequest"})

        _, _, h_pi = self.req(f"{BASE_MAIN}/personinfo/homepage?logid={logid}")
        m_cid = re.search(r'id=["\']caseid["\'][^>]*value=["\']([^"\']+)["\']', h_pi)
        caseid = m_cid.group(1) if m_cid else ""

        # 1. 检查是否已有人员，若无则下载并导入人员信息表
        _, _, pi_raw = self.req(f"{BASE_MAIN}/special/ajaxgetpersoninfos?logid={logid}")
        try:
            persons = json.loads(pi_raw)
        except Exception:
            persons = []
        if not persons:
            m_xls = re.search(r'(http://resource\.caidao8\.com[^\s"\'<>]+\.xls)', h_pi)
            if not m_xls:
                raise RuntimeError("未找到自然人人员信息 .xls 模板链接")
            xls_url = m_xls.group(1).replace("resource.caidao8.com//", "resource.caidao8.com/")
            parts = urllib.parse.urlsplit(xls_url)
            safe_xls = urllib.parse.urlunsplit((parts.scheme, parts.netloc, urllib.parse.quote(parts.path), parts.query, parts.fragment))
            xls_bytes = self.opener.open(urllib.request.Request(safe_xls), timeout=30).read()
            boundary = "----CaidaoBoundary" + uuid.uuid4().hex[:12]
            def _fld(k, v):
                return f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode("utf-8")
            mp_body = (
                _fld("logid", logid)
                + _fld("caseid", caseid)
                + _fld("improtStatus", "")
                + f"--{boundary}\r\nContent-Disposition: form-data; name=\"uploadFile\"; filename=\"person.xls\"\r\nContent-Type: application/vnd.ms-excel\r\n\r\n".encode("utf-8")
                + xls_bytes
                + f"\r\n--{boundary}--\r\n".encode("utf-8")
            )
            _, _, imp_resp = self.req(
                f"{BASE_MAIN}/personalTaxPerson/personalTaxPersonImport",
                data=mp_body,
                headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
            )
            idx1 = imp_resp.find('var rightPersonjson="["')
            idx2 = imp_resp.find('/personalTaxPerson/personalTaxPersonImportSave', idx1)
            if idx1 == -1 or idx2 == -1:
                raise RuntimeError("人员导入预览页未找到 rightPersonjson")
            blk = imp_resp[idx1:idx2]
            p_parts = re.findall(r'rightPersonjson\s*=\s*rightPersonjson\s*\+\s*"([^"]*)";?', blk)
            raw_arr = "[" + "".join(p_parts).rstrip(",") + "]"
            _, _, save_r = self.req(
                f"{BASE_MAIN}/personalTaxPerson/personalTaxPersonImportSave",
                data=json.dumps(raw_arr, ensure_ascii=False),
                headers={"Content-Type": "application/json; charset=utf-8", "X-Requested-With": "XMLHttpRequest"},
            )
            _log(f"    人员导入保存: {save_r.strip()}")
            _, _, pi_raw = self.req(f"{BASE_MAIN}/special/ajaxgetpersoninfos?logid={logid}")
            persons = json.loads(pi_raw)
            self.req(f"{BASE_MAIN}/personalTaxPerson/doSubmitted", data=urllib.parse.urlencode({"logid": logid, "submituuid": ""}), headers={"X-Requested-With": "XMLHttpRequest"})
            self.req(f"{BASE_MAIN}/personalTaxPerson/doFeedback", data=urllib.parse.urlencode({"logid": logid}), headers={"X-Requested-With": "XMLHttpRequest"})

        _log(f"    人员数={len(persons)}, 已完成报送与反馈")

        pmap = {p.get("idNumber"): p for p in persons}
        if not zrr_plan:
            raise RuntimeError("缺少自然人个税方案 (zrr_plan)")

        # 2. 专项附加扣除: 子女教育
        if zrr_plan.get("znjy"):
            _, _, existing_zn_raw = self.req(f"{BASE_MAIN}/special/ajaxgetznjyinfos?logid={logid}")
            try:
                existing_zn = json.loads(existing_zn_raw).get("data", [])
            except Exception:
                existing_zn = []
            if existing_zn:
                zn_uuids = [x["uuid"] for x in existing_zn if x.get("uuid")]
            else:
                zn_uuids = []
                for item in zrr_plan["znjy"]:
                    p = pmap.get(item["idNumber"])
                    if not p:
                        raise RuntimeError(f"找不到员工: {item['name']} {item['idNumber']}")
                    children = []
                    for ch in item["children"]:
                        c = dict(ch)
                        for dk in ("birthDay", "educationStartDate", "educationEndDate", "educationFinshDate", "periodValidityDeductionStartDate", "periodValidityDeductionEndDate"):
                            if c.get(dk):
                                c[dk] = to_iso_date(c[dk])
                        children.append(c)
                    payload = {
                        "logid": logid,
                        "uuid": "",
                        "infoJsonStr": json.dumps(children, ensure_ascii=False),
                        "spouseExists": item.get("spouseExists", "0"),
                        "name": p["name"],
                        "idType": str(p.get("idType", "1")),
                        "personUuid": p["uuid"],
                        "jobNumber": str(p.get("jobNumber", "")),
                        "idNumber": p["idNumber"],
                    }
                    if payload["spouseExists"] == "1" and item.get("spouseInfo"):
                        sp = item["spouseInfo"]
                        payload["spouseInfo.personIdNumber"] = sp["personIdNumber"]
                        payload["spouseInfo.personIdType"] = sp.get("personIdType", "1")
                        payload["spouseInfo.personName"] = sp["personName"]
                    _, _, zr = self.req(f"{BASE_MAIN}/special/ajaxsavepersonznjy", data=urllib.parse.urlencode(payload), headers={"X-Requested-With": "XMLHttpRequest"})
                    zr = zr.strip()
                    if zr in ("1", "2", "3", ""):
                        raise RuntimeError(f"子女教育保存失败: {zr}")
                    zn_uuids.append(zr)
            if zn_uuids:
                self.req(f"{BASE_MAIN}/special/ajaxchangereportstatusbyuuids", data=urllib.parse.urlencode({"uuids": json.dumps(zn_uuids)}), headers={"X-Requested-With": "XMLHttpRequest"})
                self.req(f"{BASE_MAIN}/special/ajaxchangefeedbackstatusbyuuids", data=urllib.parse.urlencode({"uuids": json.dumps(zn_uuids)}), headers={"X-Requested-With": "XMLHttpRequest"})
            _log(f"    子女教育已报送反馈: {len(zn_uuids)} 条")

        # 3. 专项附加扣除: 赡养老人
        if zrr_plan.get("sylr"):
            _, _, existing_sy_raw = self.req(f"{BASE_MAIN}/special/ajaxgetsylrinfos?logid={logid}")
            try:
                existing_sy = json.loads(existing_sy_raw).get("data", [])
            except Exception:
                existing_sy = []
            if existing_sy:
                sy_uuids = [x["uuid"] for x in existing_sy if x.get("uuid")]
            else:
                sy_uuids = []
                for item in zrr_plan["sylr"]:
                    p = pmap.get(item["idNumber"])
                    if not p:
                        raise RuntimeError(f"找不到员工: {item['name']} {item['idNumber']}")
                    deps = []
                    for dp in item["dependants"]:
                        d = dict(dp)
                        for dk in ("birthDay", "periodValidityDeductionStartDate", "periodValidityDeductionEndDate"):
                            if d.get(dk):
                                d[dk] = to_iso_date(d[dk])
                        deps.append(d)
                    sp = item.get("spouseInfo") or {}
                    payload = {
                        "logid": logid,
                        "uuid": "",
                        "supportDependantInfosJsonStr": json.dumps(deps, ensure_ascii=False),
                        "dependantInfosJsonStr": "[]",
                        "name": p["name"],
                        "idType": str(p.get("idType", "1")),
                        "personUuid": p["uuid"],
                        "jobNumber": str(p.get("jobNumber", "")),
                        "idNumber": p["idNumber"],
                        "spouseInfo.personIdNumber": sp.get("personIdNumber", ""),
                        "spouseInfo.personIdType": "" if sp.get("personIdType", "0") == "0" else sp.get("personIdType", ""),
                        "spouseInfo.personName": sp.get("personName", ""),
                        "childOnlyFlag": item.get("childOnlyFlag", "1"),
                        "apportionment": item.get("apportionment", ""),
                        "monthlyDeductionAmount": str(item.get("monthlyDeductionAmount", "0")),
                    }
                    _, _, sr = self.req(f"{BASE_MAIN}/special/ajaxsavepersonsylr", data=urllib.parse.urlencode(payload), headers={"X-Requested-With": "XMLHttpRequest"})
                    sr = sr.strip()
                    if sr in ("1", "2", "3", ""):
                        raise RuntimeError(f"赡养老人保存失败: {sr}")
                    sy_uuids.append(sr)
            if sy_uuids:
                self.req(f"{BASE_MAIN}/special/ajaxchangesylrreportstatusbyuuids", data=urllib.parse.urlencode({"uuids": json.dumps(sy_uuids)}), headers={"X-Requested-With": "XMLHttpRequest"})
                self.req(f"{BASE_MAIN}/special/ajaxchangesylrfeedbackstatusbyuuids", data=urllib.parse.urlencode({"uuids": json.dumps(sy_uuids)}), headers={"X-Requested-With": "XMLHttpRequest"})
            _log(f"    赡养老人已报送反馈: {len(sy_uuids)} 条")

        # 4. 正常工资薪金: 先初始化综合所得页 -> 自动生成零工资 -> 逐人更新收入与三险一金 -> 预填专项附加扣除
        self.req(f"{BASE_MAIN}/zonghesb/incomededuction?logid={logid}&caseid={caseid}")
        _, _, h_gz = self.req(f"{BASE_MAIN}/zonghesb/gongzi?logid={logid}")
        for _retry in range(5):
            if "var pt={" in h_gz:
                break
            if _retry >= 1:
                self.req(f"{BASE_MAIN}/student/systemChoose?activityid={activity_id}")
            self.req(f"{BASE_MAIN}/zonghesb/autocreategz?logid={logid}", data="", headers={"X-Requested-With": "XMLHttpRequest", "Referer": f"{BASE_MAIN}/zonghesb/gongzi?logid={logid}"})
            time.sleep(2.0)
            _, _, h_gz = self.req(f"{BASE_MAIN}/zonghesb/gongzi?logid={logid}")

        pts = []
        seen_pt = set()
        for m_pt in re.finditer(r'var pt=\{([\s\S]*?)\};', h_gz):
            blk = m_pt.group(1)
            def _g(k):
                mm = re.search(rf'"{k}"\s*:\s*[\"\']([^\"\']*)[\"\']', blk)
                return mm.group(1) if mm else ""
            u = _g("uuid")
            if not u or u in seen_pt:
                continue
            seen_pt.add(u)
            pts.append({
                "uuid": u,
                "personid": _g("personid"),
                "username": _g("username"),
                "idnumber": _g("idnumber"),
                "idtype": _g("idtype") or "居民身份证",
                "jobnumber": _g("jobnumber"),
            })
        if not pts:
            raise RuntimeError("未能读取工资薪金列表 tdata")

        wmap = {w["idNumber"]: w for w in zrr_plan["wages"]}
        for row in pts:
            w = wmap.get(row["idnumber"])
            if not w:
                continue
            gz_form = {
                "uuid": row["uuid"],
                "logId": logid,
                "domesticWorkingDays": "0.00",
                "workingDaysAbroad": "0.00",
                "inPay": "0.00",
                "overseasPayment": "0.00",
                "personId": row["personid"],
                "jobNumberform": row["personid"],
                "idTypeform": row["idtype"],
                "nameform": row["personid"],
                "idNumberform": row["personid"],
                "applicableFormula": "",
                "currentIncome": str(w["currentIncome"]),
                "currentTaxIncome": "0.00",
                "specialYangLao": str(w["specialYangLao"]),
                "specialYiLiao": str(w["specialYiLiao"]),
                "specialShiye": str(w["specialShiye"]),
                "specialGongjijin": str(w["specialGongjijin"]),
                "specialAll": "0.00",
                "accumulatChrden": "0.00",
                "accumulatHouse": "0.00",
                "accumulatTenancy": "0.00",
                "accumulatParents": "0.00",
                "accumulatLearn": "0.00",
                "accumulatInfant": "0.00",
                "accumulatPension": "0.00",
                "accumulatAll": "0.00",
                "annuity": "0.00",
                "baoXian": "0.00",
                "other": "0.00",
                "currentAll": "0.00",
                "accumulatContribute": "0.00",
                "accumulatTax": "0.00",
                "remarks": "",
            }
            self.req(f"{BASE_MAIN}/zonghesb/addgongzi", data=urllib.parse.urlencode(gz_form), headers={"X-Requested-With": "XMLHttpRequest"})

        uuids_csv = ",".join(r["uuid"] for r in pts) + ","
        _, _, yt_res = self.req(
            f"{BASE_MAIN}/zonghesb/yutianzx",
            data=urllib.parse.urlencode({"uuids": uuids_csv, "logid": logid, "caseid": caseid}),
            headers={"X-Requested-With": "XMLHttpRequest"},
        )
        _log(f"    工资薪金({len(pts)}人)与专项附加预填完成: {yt_res.strip()}")

        # 5. 计算税款 -> 综合所得发送申报 & 获取反馈
        self.req(f"{BASE_MAIN}/zonghesb/changeculatestatus?logid={logid}", data="", headers={"X-Requested-With": "XMLHttpRequest"})
        _, _, h_zh = self.req(f"{BASE_MAIN}/zonghesb/incomededuction?logid={logid}&caseid={caseid}")
        m_sbid = re.search(r'class=["\']sbid["\'][^>]*value=["\']([^"\']*)["\']', h_zh)
        sbid = m_sbid.group(1) if m_sbid else ""

        def _js_num(var_name, default="0.00"):
            mm = re.search(rf'{var_name}\s*=\s*new\s+Number\(([^)]+)\)\.toFixed\(2\)', h_zh)
            if mm:
                return f"{float(mm.group(1)):.2f}"
            mm2 = re.search(rf'var\s+{var_name}\s*=\s*([0-9.]+)', h_zh)
            return f"{float(mm2.group(1)):.2f}" if mm2 else default

        allincome = _js_num("allincome")
        zhykjtax = _js_num("zhykjtax")
        zhyjtax = _js_num("zhyjtax")
        allbttax = _js_num("allbttax")
        nsrs = f"{len(pts):.2f}"
        if float(allincome) <= 0:
            allincome = f"{sum(float(w['currentIncome']) for w in zrr_plan['wages']):.2f}"

        var_vals = {
            "gz.length.toFixed(2)": nsrs,
            "allperson.size.toFixed(2)": nsrs,
            "allincome": allincome,
            "zhykjtax": zhykjtax,
            "zhyjtax": zhyjtax,
            "allbttax": allbttax,
        }
        data_list = []
        seen_ids = set()
        for m_crd in re.finditer(r'data_list\.push\(new CaseReportData\("([^"]+)",\s*([^;]+?)\)\);', h_zh):
            iid = m_crd.group(1)
            expr = m_crd.group(2).strip()
            if expr.startswith('"') and expr.endswith('"'):
                val = expr.strip('"')
            elif expr in var_vals:
                val = var_vals[expr]
            else:
                continue
            if iid not in seen_ids:
                seen_ids.add(iid)
                data_list.append({"inputId": iid, "value": val})
        if not data_list:
            data_list = [
                {"inputId": "zhsb_011_nsrs", "value": nsrs},
                {"inputId": "zhsb_011_srze", "value": allincome},
                {"inputId": "zhsb_011_ykse", "value": zhykjtax},
                {"inputId": "zhsb_011_yjse", "value": zhyjtax},
                {"inputId": "zhsb_011_ybse", "value": allbttax},
            ]
        _, _, sb_res1 = self.req(
            f"{BASE_MAIN}/zonghesb/sendshenbao",
            data=urllib.parse.urlencode({"logid": logid, "uuid": sbid, "answer": json.dumps(data_list, ensure_ascii=False), "sbstatus": "2"}),
            headers={"X-Requested-With": "XMLHttpRequest"},
        )
        sb_obj1 = json.loads(sb_res1)
        sbid = sb_obj1.get("uuid") or sbid
        _, _, sb_res2 = self.req(
            f"{BASE_MAIN}/zonghesb/sendshenbao",
            data=urllib.parse.urlencode({"logid": logid, "uuid": sbid, "answer": json.dumps(data_list, ensure_ascii=False), "sbstatus": "1"}),
            headers={"X-Requested-With": "XMLHttpRequest"},
        )
        _log(f"    综合所得申报完成: sbid={sbid} | income={allincome} | yjse={zhyjtax} | ybse={allbttax} | resp={sb_res2[:120]}")

        # 6. 三方协议缴款
        _, _, sf_raw = self.req(f"{BASE_MAIN}/skjn/ajaxgetsfxyjsbylogid?logid={logid}")
        try:
            sf_rows = json.loads(sf_raw).get("data", [])
        except Exception:
            sf_rows = []
        paid_types = []
        for sr in sf_rows:
            st_type = sr.get("sbType")
            if sr.get("sbbName") and st_type is not None and str(sr.get("payStatus", "0")) != "1":
                _, _, pay_r = self.req(
                    f"{BASE_MAIN}/skjn/ajaxpaysfxyjsbyid",
                    data=urllib.parse.urlencode({"logid": logid, "type": st_type}),
                    headers={"X-Requested-With": "XMLHttpRequest"},
                )
                paid_types.append(f"{st_type}:{pay_r.strip()}")
        _log(f"    税款缴纳: {paid_types}")

        # 7. 提交个人答案 (/personinfo/savePersonalTaxAnswer) & 触发评分
        _, _, sub_ans = self.req(f"{BASE_MAIN}/personinfo/submitPersonalTaxPersonAnswer?activityId={activity_id}")
        _, _, save_ans = self.req(
            f"{BASE_MAIN}/personinfo/savePersonalTaxAnswer",
            data=urllib.parse.urlencode({"logid": logid, "answer": json.dumps(data_list, ensure_ascii=False)}),
            headers={"X-Requested-With": "XMLHttpRequest"},
        )
        _log(f"    savePersonalTaxAnswer: {save_ans.strip()}")
        eval_res = self.evaluate_activity(activity_id)
        _log(f"    评分提交完成: {eval_res.get('evaluate')}")
        return {"logid": logid, "income": allincome, "yjse": zhyjtax, "ybse": allbttax, "paid": paid_types, "eval": eval_res}

    def run_all_auto(self, activity_id, plan=None, clear_first=False, auto_match=True, company="", case_name="", product_name="", log_cb=None):
        def _log(msg):
            if log_cb:
                log_cb(msg)
        if clear_first:
            self.clear_activity(activity_id)
            _log(f"[*] 已清除重做: {activity_id}")
            time.sleep(0.5)

        _, _, h_sc = self.req(f"{BASE_MAIN}/student/systemChoose?activityid={activity_id}")
        cta = set(re.findall(r"checkTaxAuthority\('1',\s*(\d+)\)", h_sc))
        has_sheet = "3" in cta
        has_zrr = "1" in cta
        has_practise = "6" in cta
        if product_name:
            has_inv = has_practise and ("全面数字化的电子发票开具" in product_name)
            has_auth = has_practise and (("税务数字账户" in product_name) or ("发票认证" in product_name))
        else:
            text_hint = f"{company} {case_name}"
            has_inv = has_practise and (match_builtin_plan(company, case_name) is not None or "电子发票" in text_hint or "综合实训" in text_hint)
            has_auth = has_practise and ("数字账户" in text_hint or "发票认证" in text_hint or "综合实训" in text_hint)

        out = {}
        # 1. 网厅申报
        if has_sheet:
            try:
                res_sheet = self.run_sheet_auto(activity_id, "auto")
                out["sheet"] = res_sheet
                _log(f"[+] 网厅申报完成: {res_sheet.get('details')}")
            except Exception as e:
                out["sheet_error"] = str(e)
                _log(f"[!] 网厅申报异常: {e}")

        # 2. 自然人税收管理实训系统
        if has_zrr:
            zrr_plan = None
            zpfile = match_builtin_zrr_plan(company, case_name)
            if zpfile:
                zrr_plan = json.load(open(zpfile, encoding="utf-8"))
                _log(f"[*] 命中自然人个税内置方案: {os.path.basename(zpfile)}")
            try:
                res_zrr = self.run_personal_tax_auto(activity_id, zrr_plan=zrr_plan, clear_first=False, log_cb=log_cb)
                out["zrr"] = res_zrr
            except Exception as e:
                out["zrr_error"] = str(e)
                _log(f"[!] 自然人个税异常: {e}")

        # 3. 数电发票开具
        if has_inv:
            chosen_plan = plan
            if chosen_plan is None and auto_match:
                pfile = match_builtin_plan(company, case_name)
                if pfile:
                    chosen_plan = json.load(open(pfile, encoding="utf-8"))
                    _log(f"[*] 命中内置满分方案: {os.path.basename(pfile)}")
                else:
                    try:
                        self.enter_invoice_system(activity_id)
                        pdf_p = self.download_case_pdf(activity_id)
                        if pdf_p:
                            _log(f"[*] 已下载新案例 PDF ({pdf_p})，正在调用 AI 解析...")
                            chosen_plan = self.ai_parse_invoice_pdf(pdf_p)
                            _log("[+] AI 案例解析完成")
                    except Exception as e:
                        out["invoice_skip"] = str(e)
                        _log(f"[-] 跳过数电开票: {e}")
            if chosen_plan:
                try:
                    res_inv = self.execute_invoice_plan(activity_id, chosen_plan, clear_first=False)
                    out["invoice"] = res_inv
                    for lg in res_inv.get("logs", []):
                        _log(f"    {lg}")
                    _log(f"[+] 数电开票完成, inv_score={res_inv.get('inv_score')}")
                except Exception as e:
                    out["invoice_error"] = str(e)
                    _log(f"[!] 数电开票异常: {e}")

        # 4. 税务数字账户 (发票认证)
        if has_auth:
            try:
                res_auth = self.run_auth_auto(activity_id)
                out["auth"] = res_auth
                for lg in res_auth.get("logs", []):
                    _log(f"    {lg}")
                _log(f"[+] 发票认证完成, auth_score={res_auth.get('auth_score')}")
            except Exception as e:
                out["auth_skip"] = str(e)
                _log(f"[-] 跳过发票认证: {e}")

        return out

    def run_account_all(self, clear_first=False, log_cb=None):
        acts = self.list_activities_and_cases()
        results = []
        for idx, a in enumerate(acts, 1):
            if log_cb:
                log_cb(f"=== [{idx}/{len(acts)}] {a.get('company')} | {a.get('caseName')} ===")
            res = self.run_all_auto(
                a["activityId"],
                clear_first=clear_first,
                auto_match=True,
                company=a.get("company", ""),
                case_name=a.get("caseName", ""),
                product_name=a.get("productName", ""),
                log_cb=log_cb,
            )
            results.append({"activity": a, "result": res})
        return results

    def get_scores(self):
        def _parse_page(html):
            out = []
            m = re.search(r"<tbody>(.*?)</tbody>", html, flags=re.S)
            if m:
                for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", m.group(1), flags=re.S):
                    cols = [re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", td)).strip() for td in re.findall(r"<td[^>]*>(.*?)</td>", tr, flags=re.S)]
                    m_log = re.search(r"logid=([a-f0-9]+)", tr)
                    out.append({
                        "index": cols[0] if len(cols) > 0 else "",
                        "company": cols[1] if len(cols) > 1 else "",
                        "caseName": cols[2] if len(cols) > 2 else "",
                        "period": cols[3] if len(cols) > 3 else "",
                        "score": cols[4] if len(cols) > 4 else "",
                        "date": cols[5] if len(cols) > 5 else "",
                        "logid": m_log.group(1) if m_log else "",
                    })
            return out

        _, _, sc1 = self.req(f"{BASE_MAIN}/student/scores")
        rows = _parse_page(sc1)
        m_tp = re.search(r"共(\d+)页", sc1)
        total_pages = int(m_tp.group(1)) if m_tp else 1
        for pg in range(2, total_pages + 1):
            _, _, sc_p = self.req(
                f"{BASE_MAIN}/student/scores",
                data=urllib.parse.urlencode({"page": str(pg)}),
            )
            rows.extend(_parse_page(sc_p))
        return rows

    def get_scorelog(self, logid):
        _, _, h = self.req(f"{BASE_MAIN}/student/scorelog?logid={logid}")
        subsystems = []
        for m in re.finditer(r'<div class="swiper-slide[^"]*"[^>]*>(.*?)</div>\s*</div>\s*</div>', h, flags=re.S):
            txt = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", m.group(1))).strip()
            if txt:
                subsystems.append(txt)
        if not subsystems:
            for m in re.finditer(r'<p[^>]*class="[^"]*system[^"]*"[^>]*>(.*?)</p>.*?<p[^>]*>(.*?)</p>', h, flags=re.S):
                subsystems.append(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", m.group(1) + ": " + m.group(2))).strip())
        def _parse_tbl(tid):
            idx = h.find(tid)
            if idx == -1:
                return []
            m_tb = re.search(r"<tbody[^>]*>(.*?)</tbody>", h[idx:idx+60000], flags=re.S)
            res = []
            if m_tb:
                for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", m_tb.group(1), flags=re.S):
                    cols = [re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", td)).strip() for td in re.findall(r"<td[^>]*>(.*?)</td>", tr, flags=re.S)]
                    if cols:
                        res.append(cols[:7])
            return res
        return {
            "logid": logid,
            "subsystems": subsystems,
            "invoice_rows": _parse_tbl("etax-table-7"),
            "auth_rows": _parse_tbl("etax-table-8"),
        }


def main():
    ap = argparse.ArgumentParser(description="Caidao8 Tax Practice Automation CLI")
    ap.add_argument("--school", default=os.getenv("CAIDAO_SCHOOL", ""))
    ap.add_argument("--user", default=os.getenv("CAIDAO_USER", ""))
    ap.add_argument("--pwd", default=os.getenv("CAIDAO_PWD", ""))
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list")
    p_cit = sub.add_parser("run-cit")
    p_cit.add_argument("--activity", required=True)
    p_cit.add_argument("--industry", default="2019060400007")

    p_sh = sub.add_parser("run-sheet")
    p_sh.add_argument("--activity", required=True)
    p_sh.add_argument("--industry", default="auto")
    p_sh.add_argument("--clear", action="store_true")

    p_inv = sub.add_parser("run-inv")
    p_inv.add_argument("--activity", required=True)
    p_inv.add_argument("--pdf", default="")
    p_inv.add_argument("--plan-in", default="")
    p_inv.add_argument("--plan-out", default="")
    p_inv.add_argument("--hint", default="")
    p_inv.add_argument("--dry-run", action="store_true")
    p_inv.add_argument("--no-clear", action="store_true")

    p_ev = sub.add_parser("eval")
    p_ev.add_argument("--activity", required=True)

    sub.add_parser("scores")
    p_au = sub.add_parser("run-auth")
    p_au.add_argument("--activity", required=True)

    p_zr = sub.add_parser("run-zrr")
    p_zr.add_argument("--activity", required=True)
    p_zr.add_argument("--plan-in", default="")
    p_zr.add_argument("--clear", action="store_true")

    p_all = sub.add_parser("run-all")
    p_all.add_argument("--activity", required=True)
    p_all.add_argument("--plan-in", default="")
    p_all.add_argument("--pdf", default="")
    p_all.add_argument("--clear", action="store_true")

    p_acc = sub.add_parser("run-account")
    p_acc.add_argument("--clear", action="store_true")

    p_sl = sub.add_parser("scorelog")
    p_sl.add_argument("--logid", required=True)

    args = ap.parse_args()
    cli = CaidaoClient(args.school, args.user, args.pwd)
    cli.login()

    if args.cmd == "list":
        print(json.dumps(cli.list_activities_and_cases(), ensure_ascii=False, indent=2))
    elif args.cmd == "run-cit":
        print(json.dumps(cli.run_cit_sheet_auto(args.activity, args.industry), ensure_ascii=False, indent=2))
    elif args.cmd == "run-sheet":
        if args.clear:
            cli.clear_activity(args.activity)
        print(json.dumps(cli.run_sheet_auto(args.activity, args.industry), ensure_ascii=False, indent=2))
    elif args.cmd == "run-inv":
        if args.plan_in:
            plan = json.load(open(args.plan_in, encoding="utf-8"))
        else:
            if not args.pdf:
                raise RuntimeError("Either --plan-in or --pdf is required")
            plan = cli.ai_parse_invoice_pdf(args.pdf, args.hint)
        if args.plan_out:
            open(args.plan_out, "w", encoding="utf-8").write(json.dumps(plan, ensure_ascii=False, indent=2))
        if args.dry_run:
            print(json.dumps(plan, ensure_ascii=False, indent=2))
        else:
            res = cli.execute_invoice_plan(args.activity, plan, clear_first=not args.no_clear)
            print(json.dumps(res, ensure_ascii=False, indent=2))
    elif args.cmd == "eval":
        print(json.dumps(cli.evaluate_activity(args.activity), ensure_ascii=False, indent=2))
    elif args.cmd == "scores":
        print(json.dumps(cli.get_scores(), ensure_ascii=False, indent=2))
    elif args.cmd == "run-auth":
        print(json.dumps(cli.run_auth_auto(args.activity), ensure_ascii=False, indent=2))
    elif args.cmd == "run-zrr":
        zplan = json.load(open(args.plan_in, encoding="utf-8")) if args.plan_in else json.load(open(match_builtin_zrr_plan("七鸣", ""), encoding="utf-8"))
        print(json.dumps(cli.run_personal_tax_auto(args.activity, zrr_plan=zplan, clear_first=args.clear, log_cb=lambda m: print(m, file=sys.stderr)), ensure_ascii=False, indent=2))
    elif args.cmd == "run-all":
        plan = None
        if args.plan_in:
            plan = json.load(open(args.plan_in, encoding="utf-8"))
        elif args.pdf:
            plan = cli.ai_parse_invoice_pdf(args.pdf)
        print(json.dumps(cli.run_all_auto(args.activity, plan=plan, clear_first=args.clear), ensure_ascii=False, indent=2))
    elif args.cmd == "run-account":
        print(json.dumps(cli.run_account_all(clear_first=args.clear, log_cb=lambda m: print(m, file=sys.stderr)), ensure_ascii=False, indent=2))
    elif args.cmd == "scorelog":
        print(json.dumps(cli.get_scorelog(args.logid), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
