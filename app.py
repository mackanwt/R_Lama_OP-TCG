import base64
import json
import re
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Tuple

import pandas as pd
import requests
import streamlit as st

# --- KONFIGURATION ---
st.set_page_config(page_title="One Piece TCG Samling", layout="wide")

COLLECTION_FILE = "onepiece_collection_data.json"
SETS_FILE = "onepiece_sets.json"
IMAGES_DIR = "card_images"

DEFAULT_VARIANTS = ["Normal", "Foil", "Parallel / AA", "Manga Rare", "SP", "Promo"]
DEFAULT_CONDITIONS = ["NM", "EX", "GD", "LP", "PL", "PO"]
DEFAULT_IMG_TEMPLATE = "https://en.onepiece-cardgame.com/images/cardlist/card/{code}.png"

# --- GITHUB-HJÄLPFUNKTIONER (med lokal fallback för testkörning) ---
def has_github_secrets() -> bool:
    try:
        return bool(st.secrets.get("GITHUB_TOKEN") and st.secrets.get("GITHUB_REPO"))
    except Exception:
        return False

def get_github_config() -> Tuple[str, str, str]:
    token = st.secrets["GITHUB_TOKEN"]
    repo = st.secrets["GITHUB_REPO"]
    branch = st.secrets.get("GITHUB_BRANCH", "main")
    return token, repo, branch

def github_headers(token: str) -> Dict[str, str]:
    return {"Authorization": f"token {token}", "Accept": "application/vnd.github.v3+json"}

def github_raw_image_url(code: str) -> str:
    _, repo, branch = get_github_config()
    safe_code = re.sub(r"[^A-Za-z0-9_-]", "", code or "")
    return f"https://raw.githubusercontent.com/{repo}/{branch}/{IMAGES_DIR}/{safe_code}.png"

def github_file_exists(file_path: str) -> bool:
    if not has_github_secrets():
        return False
    token, repo, branch = get_github_config()
    url = f"https://api.github.com/repos/{repo}/contents/{file_path}?ref={branch}"
    try:
        r = requests.get(url, headers=github_headers(token), timeout=6)
        return r.status_code == 200
    except Exception:
        return False

def mirror_image_to_github(code: str, img_bytes: bytes, overwrite: bool = False) -> Tuple[bool, str]:
    if not has_github_secrets() or not img_bytes:
        return False, "Saknar GitHub-secrets eller bilddata"
    token, repo, branch = get_github_config()
    safe_code = re.sub(r"[^A-Za-z0-9_-]", "", code or "")
    if not safe_code:
        return False, "Ogiltig kortkod"

    file_path = f"{IMAGES_DIR}/{safe_code}.png"
    url = f"https://api.github.com/repos/{repo}/contents/{file_path}"
    headers = github_headers(token)

    sha = None
    try:
        r = requests.get(f"{url}?ref={branch}", headers=headers, timeout=6)
        if r.status_code == 200:
            if not overwrite:
                return True, "Finns redan i GitHub"
            sha = r.json().get("sha")
    except Exception:
        pass

    payload = {
        "message": f"Spegla bild för {safe_code}",
        "content": base64.b64encode(img_bytes).decode("utf-8"),
        "branch": branch,
    }
    if sha:
        payload["sha"] = sha

    try:
        res = requests.put(url, headers=headers, json=payload, timeout=12)
        if res.status_code in (200, 201):
            return True, "Speglad till GitHub"
        return False, res.text
    except Exception as e:
        return False, str(e)

def load_json_data(file_path: str, default_data: Any) -> Any:
    if has_github_secrets():
        token, repo, branch = get_github_config()
        url = f"https://api.github.com/repos/{repo}/contents/{file_path}?ref={branch}"
        try:
            response = requests.get(url, headers=github_headers(token), timeout=6)
            if response.status_code == 200:
                content = base64.b64decode(response.json()["content"]).decode("utf-8")
                if content.strip():
                    return json.loads(content)
        except Exception as e:
            st.warning(f"Kunde inte läsa {file_path} från GitHub ({e}). Försöker lokalt.")

    local_path = Path(file_path)
    if local_path.exists():
        try:
            return json.loads(local_path.read_text(encoding="utf-8"))
        except Exception as e:
            st.error(f"JSON-fel i lokal fil **{file_path}**: {e}")
    return default_data

def save_json_data(file_path: str, content: Any, commit_message: str) -> Tuple[bool, str]:
    if has_github_secrets():
        token, repo, branch = get_github_config()
        url = f"https://api.github.com/repos/{repo}/contents/{file_path}"
        headers = github_headers(token)

        sha = None
        try:
            r = requests.get(f"{url}?ref={branch}", headers=headers, timeout=6)
            if r.status_code == 200:
                sha = r.json().get("sha")
        except Exception:
            pass

        encoded = base64.b64encode(
            json.dumps(content, ensure_ascii=False, indent=2).encode("utf-8")
        ).decode("utf-8")
        payload = {"message": commit_message, "content": encoded, "branch": branch}
        if sha:
            payload["sha"] = sha

        try:
            res = requests.put(url, headers=headers, json=payload, timeout=10)
            if res.status_code in (200, 201):
                return True, "Sparat till GitHub"
            return False, res.text
        except Exception as e:
            return False, str(e)

    try:
        Path(file_path).write_text(
            json.dumps(content, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return True, "Sparat lokalt (ingen GitHub-konfiguration hittades)"
    except Exception as e:
        return False, str(e)

# --- VÄXELKURS ---
@st.cache_data(ttl=3600)
def get_eur_sek_rate() -> float:
    try:
        resp = requests.get("https://open.er-api.com/v6/latest/EUR", timeout=5)
        if resp.status_code == 200:
            return float(resp.json()["rates"]["SEK"])
    except Exception:
        pass
    return 11.28

eur_to_sek = get_eur_sek_rate()

# --- SERVER-CACHE FÖR BILDER ---
@st.cache_data(ttl=86400, show_spinner=False)
def fetch_image_bytes(url: str) -> Tuple[bytes | None, str]:
    if not url:
        return None, "Ingen bild-URL"
    headers = {
        "User-Agent": "Mozilla/5.0",
        "Referer": "https://en.onepiece-cardgame.com/",
        "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
    }
    try:
        resp = requests.get(url, headers=headers, timeout=8)
        if resp.status_code == 200 and resp.content:
            content_type = resp.headers.get("Content-Type", "")
            if "image" in content_type or resp.content[:8] == b"\x89PNG\r\n\x1a\n":
                return resp.content, ""
            return None, "Svaret var inte en bild"
        return None, f"HTTP {resp.status_code}"
    except Exception as e:
        return None, str(e)

def render_card_image(
    url: str,
    caption: str = "",
    width: int | None = None,
    use_container_width: bool = False,
) -> None:
    img_bytes, err = fetch_image_bytes(url)
    if img_bytes:
        if use_container_width:
            st.image(img_bytes, caption=caption or None, use_container_width=True)
        else:
            st.image(img_bytes, caption=caption or None, width=width or 180)
    else:
        st.caption(f"🖼️ Bild ej tillgänglig ({err or 'CORP/blockerad'})")

# --- PARSER & BILD-URL ---
def parse_onepiece_code(raw_text: str) -> Tuple[str, str, str]:
    cleaned = (raw_text or "").strip().upper().replace(" ", "-")
    match = re.match(r"^([A-Z]{1,5}\d{0,2})-?(\d{1,3})$", cleaned)
    if not match:
        return "", "", cleaned
    set_bet = match.group(1)
    card_nr = f"{int(match.group(2)):03d}"
    return set_bet, card_nr, f"{set_bet}-{card_nr}"

def find_set_info(sets_db: List[Dict[str, Any]], set_bet: str) -> Dict[str, Any]:
    target = (set_bet or "").upper()
    for s in sets_db:
        if str(s.get("SetBet", "")).upper() == target:
            return s
    return {}

def build_image_url(set_info: Dict[str, Any], full_code: str) -> str:
    if not full_code:
        return ""
    template = set_info.get("ImageTemplate") or DEFAULT_IMG_TEMPLATE
    return template.format(code=full_code)

def generate_cardmarket_search_url(full_code: str, name: str = "") -> str:
    q = f"one piece {full_code} {name} cardmarket".strip()
    return f"https://www.google.com/search?q={q.replace(' ', '+')}"

# --- LADDA DATA ---
if "op_sets" not in st.session_state:
    raw_sets = load_json_data(SETS_FILE, [])
    st.session_state.op_sets = sorted(
        raw_sets, key=lambda x: (x.get("ReleaseDate", "9999-99"), x.get("SetBet", ""))
    )

if "op_collection" not in st.session_state:
    data = load_json_data(COLLECTION_FILE, [])
    st.session_state.op_collection = data if isinstance(data, list) else []

sets_db = st.session_state.op_sets
collection = st.session_state.op_collection

# --- RUBRIK & VÄXELKURS ---
col_title, col_rate = st.columns([3, 1.4])
with col_title:
    st.title("🏴‍☠️ One Piece TCG Samling")
with col_rate:
    st.info(f"💱 1 EUR = **{eur_to_sek:.2f} SEK**")

tab1, tab2, tab3 = st.tabs(["📊 Samling", "⚡ Snabb-registrering", "📁 Set & Bildsynk"])

# ==============================================================================
# FLIK 1: SAMLING
# ==============================================================================
with tab1:
    if not collection:
        st.info("Samlingen är tom. Lägg till ditt första kort i fliken **Snabb-registrering**.")
    else:
        df = pd.DataFrame(collection)

        for col, default in {
            "Antal": 1,
            "Köpt för (EUR)": 0.0,
            "Köpt för (SEK)": 0.0,
            "Värde (EUR)": 0.0,
            "Variant": "Normal",
            "Skick": "NM",
            "Namn": "",
            "Bild": "",
            "ReleaseDate": "",
            "SetName": "",
        }.items():
            if col not in df.columns:
                df[col] = default

        df["Antal"] = pd.to_numeric(df["Antal"], errors="coerce").fillna(1).astype(int)
        df["Köpt för (EUR)"] = pd.to_numeric(df["Köpt för (EUR)"], errors="coerce").fillna(0.0)
        df["Köpt för (SEK)"] = pd.to_numeric(df["Köpt för (SEK)"], errors="coerce").fillna(
            df["Köpt för (EUR)"] * eur_to_sek
        ).round(2)
        df["Värde (EUR)"] = pd.to_numeric(df["Värde (EUR)"], errors="coerce").fillna(0.0)
        df["Värde (SEK)"] = (df["Värde (EUR)"] * eur_to_sek).round(2)

        f1, f2, f3 = st.columns([2, 2, 1.5])
        with f1:
            all_sets = sorted(df["SetBet"].dropna().unique().tolist()) if "SetBet" in df.columns else []
            sel_sets = st.multiselect("Filtrera på set", options=all_sets, default=[])
        with f2:
            all_vars = sorted(df["Variant"].dropna().unique().tolist())
            sel_vars = st.multiselect("Filtrera på variant", options=all_vars, default=[])
        with f3:
            view_mode = st.radio("Vy", ["📱 Mobilkort", "🖥️ Tabell"], horizontal=True)

        filtered = df.copy()
        if sel_sets:
            filtered = filtered[filtered["SetBet"].isin(sel_sets)]
        if sel_vars:
            filtered = filtered[filtered["Variant"].isin(sel_vars)]

        sort_cols = [c for c in ["ReleaseDate", "SetBet", "Kod"] if c in filtered.columns]
        if sort_cols:
            filtered = filtered.sort_values(by=sort_cols)

        tot_cards = int(filtered["Antal"].sum())
        tot_bought_eur = (filtered["Köpt för (EUR)"] * filtered["Antal"]).sum()
        tot_bought_sek = (filtered["Köpt för (SEK)"] * filtered["Antal"]).sum()
        tot_val_eur = (filtered["Värde (EUR)"] * filtered["Antal"]).sum()
        tot_val_sek = (filtered["Värde (SEK)"] * filtered["Antal"]).sum()

        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Antal kort", f"{tot_cards}")
        m2.metric("Totalt köpt", f"{tot_bought_eur:.2f} €", f"{tot_bought_sek:.2f} kr")
        m3.metric("Totalt värde", f"{tot_val_eur:.2f} €", f"{tot_val_sek:.2f} kr")
        m4.metric("Vinst / Förlust", f"{(tot_val_eur - tot_bought_eur):.2f} €", f"{(tot_val_sek - tot_bought_sek):.2f} kr")

        st.divider()

        if view_mode == "📱 Mobilkort":
            for _, row in filtered.iterrows():
                with st.container(border=True):
                    c_img, c_info = st.columns([1, 2.2])
                    with c_img:
                        render_card_image(row.get("Bild", ""), use_container_width=True)
                    with c_info:
                        title = f"**{row.get('Kod', '')}**"
                        if row.get("Namn"):
                            title += f" — {row['Namn']}"
                        st.markdown(title)
                        st.caption(
                            f"{row.get('SetName', row.get('SetBet', ''))} ({row.get('ReleaseDate', '-')}) • "
                            f"{row.get('Variant', 'Normal')} • {row.get('Skick', 'NM')}"
                        )
                        st.write(
                            f"Antal: **{row['Antal']}** | "
                            f"Köpt: **{row['Köpt för (EUR)']:.2f} €** ({row['Köpt för (SEK)']:.0f} kr) | "
                            f"Värde: **{row['Värde (EUR)']:.2f} €** ({row['Värde (SEK)']:.0f} kr)"
                        )
                        if row.get("Google Sök"):
                            st.link_button("🔍 Sök på Cardmarket", row["Google Sök"])
        else:
            display_cols = [
                "_id", "Bild", "Kod", "Namn", "SetBet", "SetName", "ReleaseDate",
                "Variant", "Skick", "Antal", "Köpt för (EUR)", "Köpt för (SEK)",
                "Värde (EUR)", "Värde (SEK)", "Google Sök",
            ]
            existing_cols = [c for c in display_cols if c in filtered.columns]

            edited_df = st.data_editor(
                filtered[existing_cols],
                column_config={
                    "_id": None,
                    "Bild": None,
                    "Kod": st.column_config.TextColumn("Kod", disabled=True),
                    "SetBet": st.column_config.TextColumn("Set", disabled=True),
                    "SetName": st.column_config.TextColumn("Setnamn", disabled=True),
                    "ReleaseDate": st.column_config.TextColumn("Release", disabled=True),
                    "Variant": st.column_config.SelectboxColumn("Variant", options=DEFAULT_VARIANTS),
                    "Skick": st.column_config.SelectboxColumn("Skick", options=DEFAULT_CONDITIONS),
                    "Antal": st.column_config.NumberColumn("Antal", min_value=1, step=1, format="%d"),
                    "Köpt för (EUR)": st.column_config.NumberColumn("Köpt (€)", format="%.2f €"),
                    "Köpt för (SEK)": st.column_config.NumberColumn("Köpt (kr)", format="%.2f kr"),
                    "Värde (EUR)": st.column_config.NumberColumn("Värde (€)", format="%.2f €"),
                    "Värde (SEK)": st.column_config.NumberColumn("Värde (kr)", format="%.2f kr", disabled=True),
                    "Google Sök": st.column_config.LinkColumn("Cardmarket", display_text="🔍 Sök"),
                },
                hide_index=True,
                use_container_width=True,
                key="op_editor",
            )

            if st.button("💾 Spara ändringar", type="primary"):
                edited_map = {row["_id"]: row for row in edited_df.to_dict(orient="records") if row.get("_id")}
                updated_collection = []
                for orig in collection:
                    cid = orig.get("_id")
                    if cid in edited_map:
                        r = edited_map[cid]
                        orig["Namn"] = str(r.get("Namn", "")).strip()
                        orig["Variant"] = r.get("Variant", "Normal")
                        orig["Skick"] = r.get("Skick", "NM")
                        orig["Antal"] = int(r.get("Antal", 1) or 1)

                        saved_k_sek = orig.get("Köpt för (SEK)")
                        old_k_eur = float(orig.get("Köpt för (EUR)", 0.0) or 0.0)
                        new_k_eur = float(r.get("Köpt för (EUR)", 0.0) or 0.0)
                        new_k_sek = float(r.get("Köpt för (SEK)", 0.0) or 0.0)

                        if (
                            saved_k_sek is not None
                            and abs(new_k_sek - float(saved_k_sek)) > 1e-4
                            and abs(new_k_eur - old_k_eur) <= 1e-4
                        ):
                            orig["Köpt för (SEK)"] = round(new_k_sek, 2)
                            orig["Köpt för (EUR)"] = round(new_k_sek / eur_to_sek, 2) if eur_to_sek else 0.0
                        elif abs(new_k_eur - old_k_eur) > 1e-4:
                            orig["Köpt för (EUR)"] = round(new_k_eur, 2)
                            orig["Köpt för (SEK)"] = round(new_k_eur * eur_to_sek, 2)

                        orig["Värde (EUR)"] = round(float(r.get("Värde (EUR)", 0.0) or 0.0), 2)
                        orig["Google Sök"] = generate_cardmarket_search_url(orig.get("Kod", ""), orig.get("Namn", ""))
                    updated_collection.append(orig)

                ok, msg = save_json_data(COLLECTION_FILE, updated_collection, "Uppdaterade One Piece TCG samling")
                if ok:
                    st.session_state.op_collection = updated_collection
                    st.success(msg)
                    st.rerun()
                else:
                    st.error(f"Kunde inte spara: {msg}")

# ==============================================================================
# FLIK 2: SNABB-REGISTRERING
# ==============================================================================
with tab2:
    st.subheader("⚡ Snabb-registrering")
    st.caption("Skriv kortets kod (t.ex. `OP16-054`). För AA/Parallel/Promo kan du ange egen bild-URL nedan.")

    raw_code = st.text_input("Kortkod", placeholder="T.ex. OP16-054 eller ST01-001", key="reg_code")
    set_bet, card_nr, full_code = parse_onepiece_code(raw_code)
    set_info = find_set_info(sets_db, set_bet) if set_bet else {}
    auto_img_url = build_image_url(set_info, full_code) if full_code and set_bet else ""

    if raw_code:
        p_img, p_meta = st.columns([1, 2.5])
        with p_img:
            if auto_img_url:
                render_card_image(auto_img_url, caption=full_code, width=180)
        with p_meta:
            if set_info:
                st.success(f"Matchade **{set_info.get('SetName')}** ({set_bet}) — Släppt: {set_info.get('ReleaseDate', '-')}")
            elif set_bet:
                st.warning(f"Koden tolkades som **{full_code}**, men setet **{set_bet}** finns inte i `onepiece_sets.json`.")
            else:
                st.warning("Kunde inte tolka koden. Använd formatet t.ex. `OP16-054`.")

    c1, c2, c3, c4 = st.columns([2, 1.2, 1, 0.8])
    with c1:
        reg_name = st.text_input("Kortnamn (valfritt)", placeholder="T.ex. Monkey.D.Luffy")
    with c2:
        reg_variant = st.selectbox("Variant", DEFAULT_VARIANTS)
    with c3:
        reg_cond = st.selectbox("Skick", DEFAULT_CONDITIONS)
    with c4:
        reg_qty = st.number_input("Antal", min_value=1, step=1, value=1)

    override_img = st.text_input(
        "Egen bild-URL (valfritt — används för AA/Parallel/Promo om autolänken inte stämmer)",
        value="",
    )

    for k in ["op_kopt_eur", "op_kopt_sek", "op_varde_eur", "op_varde_sek"]:
        if k not in st.session_state:
            st.session_state[k] = 0.0

    def sync_k_eur():
        st.session_state.op_kopt_sek = round(st.session_state.op_kopt_eur * eur_to_sek, 2)

    def sync_k_sek():
        st.session_state.op_kopt_eur = round(st.session_state.op_kopt_sek / eur_to_sek, 2) if eur_to_sek else 0.0

    def sync_v_eur():
        st.session_state.op_varde_sek = round(st.session_state.op_varde_eur * eur_to_sek, 2)

    def sync_v_sek():
        st.session_state.op_varde_eur = round(st.session_state.op_varde_sek / eur_to_sek, 2) if eur_to_sek else 0.0

    p1, p2, p3, p4 = st.columns(4)
    with p1:
        k_eur = st.number_input("Köpt för (EUR)", min_value=0.0, step=0.5, format="%.2f", key="op_kopt_eur", on_change=sync_k_eur)
    with p2:
        k_sek = st.number_input("Köpt för (SEK)", min_value=0.0, step=5.0, format="%.2f", key="op_kopt_sek", on_change=sync_k_sek)
    with p3:
        v_eur = st.number_input("Värde (EUR)", min_value=0.0, step=0.5, format="%.2f", key="op_varde_eur", on_change=sync_v_eur)
    with p4:
        st.number_input("Värde (SEK)", min_value=0.0, step=5.0, format="%.2f", key="op_varde_sek", on_change=sync_v_sek)

    if st.button("➕ Lägg till kort", type="primary", use_container_width=True):
        if not set_bet or not full_code:
            st.warning("Fyll i en giltig kortkod (t.ex. `OP16-054`).")
        else:
            source_img = override_img.strip() or auto_img_url
            final_img = source_img
            mirror_note = ""

            if has_github_secrets() and source_img:
                img_bytes, err = fetch_image_bytes(source_img)
                if img_bytes:
                    ok_img, msg_img = mirror_image_to_github(full_code, img_bytes, overwrite=False)
                    if ok_img:
                        final_img = github_raw_image_url(full_code)
                        mirror_note = f" • {msg_img}"
                else:
                    mirror_note = f" • Bild ej speglad ({err})"

            new_card = {
                "_id": str(uuid.uuid4()),
                "Kod": full_code,
                "SetBet": set_bet,
                "Kortnr.": card_nr,
                "SetName": set_info.get("SetName", ""),
                "ReleaseDate": set_info.get("ReleaseDate", ""),
                "Namn": reg_name.strip(),
                "Variant": reg_variant,
                "Skick": reg_cond,
                "Antal": int(reg_qty),
                "Köpt för (EUR)": round(k_eur, 2),
                "Köpt för (SEK)": round(k_sek, 2),
                "Värde (EUR)": round(v_eur, 2),
                "Bild": final_img,
                "Google Sök": generate_cardmarket_search_url(full_code, reg_name.strip()),
            }
            collection.append(new_card)
            ok, msg = save_json_data(COLLECTION_FILE, collection, f"Lade till {full_code}")
            if ok:
                st.session_state.op_collection = collection
                st.success(f"Lade till **{full_code}**! ({msg}{mirror_note})")
                st.rerun()
            else:
                st.error(f"Kunde inte spara: {msg}")

# ==============================================================================
# FLIK 3: SET & BILDSYNK
# ==============================================================================
with tab3:
    st.subheader("🖼️ Synka saknade bilder till GitHub")
    st.caption(
        "Hämtar bara kort som saknar speglad fil i `card_images/` och skriver inte över manuellt uppladdade/rättade bilder."
    )

    if not has_github_secrets():
        st.warning("GitHub-secrets (`GITHUB_TOKEN` och `GITHUB_REPO`) saknas – bildsynk är inaktiv i lokalt läge.")
    elif not collection:
        st.info("Inga kort i samlingen att synka.")
    else:
        delay_sec = st.slider("Paus mellan bildanrop (sekunder)", min_value=0.2, max_value=2.0, value=0.4, step=0.1)
        if st.button("🔄 Synka saknade bilder till GitHub", type="primary"):
            synced, skipped, failed = 0, 0, []
            updated_any = False
            progress = st.progress(0.0)
            status_box = st.empty()

            total = len(collection)
            for idx, card in enumerate(collection, start=1):
                code = str(card.get("Kod", "")).strip()
                safe_code = re.sub(r"[^A-Za-z0-9_-]", "", code)
                if not safe_code:
                    skipped += 1
                    progress.progress(idx / total)
                    continue

                img_path = f"{IMAGES_DIR}/{safe_code}.png"
                raw_url = github_raw_image_url(safe_code)

                if github_file_exists(img_path):
                    if card.get("Bild") != raw_url and not str(card.get("Bild", "")).startswith("http"):
                        card["Bild"] = raw_url
                        updated_any = True
                    skipped += 1
                else:
                    source_url = card.get("Bild") or build_image_url(find_set_info(sets_db, card.get("SetBet", "")), safe_code)
                    img_bytes, err = fetch_image_bytes(source_url)
                    if img_bytes:
                        ok_img, _ = mirror_image_to_github(safe_code, img_bytes, overwrite=False)
                        if ok_img:
                            card["Bild"] = raw_url
                            synced += 1
                            updated_any = True
                        else:
                            failed.append(f"{safe_code} (GitHub-fel)")
                    else:
                        failed.append(f"{safe_code} ({err or 'kunde ej hämtas'})")
                    time.sleep(delay_sec)

                status_box.caption(f"Bearbetade {idx}/{total}: {safe_code}")
                progress.progress(idx / total)

            if updated_any:
                ok_save, msg_save = save_json_data(COLLECTION_FILE, collection, "Uppdaterade speglade bild-URL:er")
                if ok_save:
                    st.session_state.op_collection = collection
                else:
                    st.warning(f"Bilder synkades, men JSON kunde inte sparas: {msg_save}")

            st.success(f"Klart: **{synced}** nya speglade, **{skipped}** redan klara.")
            if failed:
                st.warning("Kunde inte synka: " + ", ".join(failed))

    st.divider()
    st.subheader("📁 Set-databas")
    if sets_db:
        sets_df = pd.DataFrame(sets_db)
        cols = [c for c in ["ReleaseDate", "SetBet", "SetName", "Language"] if c in sets_df.columns]
        st.dataframe(sets_df[cols], hide_index=True, use_container_width=True)
    else:
        st.info("Inga set laddades från `onepiece_sets.json`.")

st.divider()
st.caption("Card data by [cardmarket.pro](https://cardmarket.pro)")
