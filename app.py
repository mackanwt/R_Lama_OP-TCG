import base64
import json
import re
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Tuple
from urllib.parse import quote_plus

import pandas as pd
import requests
import streamlit as st

# --- KONFIGURATION ---
st.set_page_config(page_title="One Piece TCG Samling", layout="wide")

COLLECTION_FILE = "onepiece_collection_data.json"
SETS_FILE = "onepiece_sets.json"
IMAGES_DIR = "card_images"

OP_COLORS = ["Red", "Green", "Blue", "Purple", "Black", "Yellow"]
COLOR_EMOJIS = {
    "Red": "🔴",
    "Green": "🟢",
    "Blue": "🔵",
    "Purple": "🟣",
    "Black": "⚫",
    "Yellow": "🟡",
}

DEFAULT_VARIANTS = ["L", "C", "UC", "R", "SR", "SEC", "SP", "TR", "MR", "AA"]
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

def sanitize_code(code: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "", code or "")

def github_contents_url(repo: str, file_path: str) -> str:
    return f"https://api.github.com/repos/{repo}/contents/{file_path}"

def github_get_sha(repo: str, file_path: str, branch: str, headers: Dict[str, str]) -> Tuple[str | None, int | None, str]:
    url = f"{github_contents_url(repo, file_path)}?ref={branch}"
    try:
        r = requests.get(url, headers=headers, timeout=6)
        if r.status_code == 200:
            return r.json().get("sha"), 200, ""
        return None, r.status_code, f"Kunde inte läsa fil ({r.status_code})"
    except Exception as e:
        return None, None, str(e)

def github_raw_image_url(code: str) -> str:
    safe_code = sanitize_code(code)
    if not safe_code:
        return ""
    try:
        _, repo, branch = get_github_config()
    except Exception:
        return ""
    return f"https://raw.githubusercontent.com/{repo}/{branch}/{IMAGES_DIR}/{safe_code}.png"

def github_file_exists(file_path: str) -> bool:
    if not has_github_secrets():
        return False
    token, repo, branch = get_github_config()
    _, status, _ = github_get_sha(repo, file_path, branch, github_headers(token))
    return status == 200

def mirror_image_to_github(code: str, img_bytes: bytes, overwrite: bool = False) -> Tuple[bool, str]:
    if not has_github_secrets() or not img_bytes:
        return False, "Saknar GitHub-secrets eller bilddata"
    token, repo, branch = get_github_config()
    safe_code = sanitize_code(code)
    if not safe_code:
        return False, "Ogiltig kortkod"

    file_path = f"{IMAGES_DIR}/{safe_code}.png"
    url = github_contents_url(repo, file_path)
    headers = github_headers(token)

    sha, status, _ = github_get_sha(repo, file_path, branch, headers)
    if status == 200 and not overwrite:
        return True, "Finns redan i GitHub"

    payload: Dict[str, Any] = {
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

def delete_github_image(code: str) -> Tuple[bool, str]:
    if not has_github_secrets():
        return False, "Saknar GitHub-secrets"
    token, repo, branch = get_github_config()
    safe_code = sanitize_code(code)
    if not safe_code:
        return False, "Ogiltig kortkod"

    file_path = f"{IMAGES_DIR}/{safe_code}.png"
    url = github_contents_url(repo, file_path)
    headers = github_headers(token)

    sha, status, err = github_get_sha(repo, file_path, branch, headers)
    if status == 404:
        return True, "Ingen bildfil i GitHub"
    if status != 200 or not sha:
        return False, err or "Saknar fil-SHA"

    payload = {
        "message": f"Radera bild för {safe_code}",
        "sha": sha,
        "branch": branch,
    }
    try:
        res = requests.delete(url, headers=headers, json=payload, timeout=12)
        if res.status_code in (200, 204):
            return True, "Bild raderad från GitHub"
        return False, res.text
    except Exception as e:
        return False, str(e)

def load_json_data(file_path: str, default_data: Any) -> Any:
    if has_github_secrets():
        token, repo, branch = get_github_config()
        url = f"{github_contents_url(repo, file_path)}?ref={branch}"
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
        url = github_contents_url(repo, file_path)
        headers = github_headers(token)

        sha, _, _ = github_get_sha(repo, file_path, branch, headers)
        encoded = base64.b64encode(
            json.dumps(content, ensure_ascii=False, indent=2).encode("utf-8")
        ).decode("utf-8")
        payload: Dict[str, Any] = {"message": commit_message, "content": encoded, "branch": branch}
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
            st.image(img_bytes, caption=caption or None, width=width or 140)
    else:
        st.caption(f"🖼️ Bild ej tillgänglig ({err or 'CORP/blockerad'})")

# --- PARSER & BILD-URL ---
def parse_onepiece_code(raw_text: str) -> Tuple[str, str, str, str, str]:
    """
    Tolkar t.ex.:
    - 'OP16-054' -> ('OP16', '054', '', 'OP16-054', 'OP16-054')
    - 'OP16-006P' -> ('OP16', '006', 'P', 'OP16-006P', 'OP16-006')
    - 'OP16-098AA' -> ('OP16', '098', 'AA', 'OP16-098AA', 'OP16-098')
    - 'P-001' -> ('P', '001', '', 'P-001', 'P-001')
    """
    cleaned = (raw_text or "").strip().upper().replace(" ", "-")
    match = re.match(r"^([A-Z]{1,5}\d{0,2})-?(\d{1,3})([A-Z]{0,4})$", cleaned)
    if not match:
        return "", "", "", cleaned, cleaned
    set_bet = match.group(1)
    card_nr = f"{int(match.group(2)):03d}"
    suffix = match.group(3)
    base_code = f"{set_bet}-{card_nr}"
    full_code = f"{base_code}{suffix}"
    return set_bet, card_nr, suffix, full_code, base_code

def suggested_variant_from_suffix(suffix: str) -> str | None:
    mapping = {
        "AA": "AA",
        "PA": "AA",
        "P": "SP",
        "SP": "SP",
        "SEC": "SEC",
        "SR": "SR",
        "MR": "MR",
        "TR": "TR",
        "L": "L",
    }
    return mapping.get((suffix or "").upper())

def find_set_info(sets_db: List[Dict[str, Any]], set_bet: str) -> Dict[str, Any]:
    target = (set_bet or "").upper()
    for s in sets_db:
        if str(s.get("SetBet", "")).upper() == target:
            return s
    return {}

def build_image_url(set_info: Dict[str, Any], base_code: str) -> str:
    if not base_code:
        return ""
    template = set_info.get("ImageTemplate") or DEFAULT_IMG_TEMPLATE
    return template.format(code=base_code)

def generate_cardmarket_search_url(base_code: str, name: str = "") -> str:
    q = f"one piece {base_code} {name} cardmarket".strip()
    return f"https://www.google.com/search?q={quote_plus(q)}"

def normalize_colors(val: Any) -> List[str]:
    if isinstance(val, list):
        return [c for c in val if c in OP_COLORS]
    if isinstance(val, str) and val.strip():
        parts = [p.strip().capitalize() for p in re.split(r"[,/]", val)]
        return [c for c in parts if c in OP_COLORS]
    return []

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

# --- RUBRIK, VÄXELKURS & KNAPP FÖR ATT UPPDATERA VÄRDEN ---
col_title, col_rate, col_sync_val = st.columns([2.6, 1.2, 1.2])
with col_title:
    st.title("🏴‍☠️ One Piece TCG Samling")
with col_rate:
    st.info(f"💱 1 EUR = **{eur_to_sek:.2f} SEK**")
with col_sync_val:
    if st.button(
        "🔄 Uppdatera värden",
        use_container_width=True,
        help="Räknar om Värde (SEK) för alla kort mot dagens EUR/SEK-kurs och sparar. Köpt för behålls låst.",
    ):
        if collection:
            for c in collection:
                v_eur = float(c.get("Värde (EUR)", 0.0) or 0.0)
                c["Värde (SEK)"] = round(v_eur * eur_to_sek, 2)
            ok, msg = save_json_data(COLLECTION_FILE, collection, "Uppdaterade Värde (SEK) mot aktuell växelkurs")
            if ok:
                st.session_state.op_collection = collection
                st.success(f"Uppdaterat! ({msg})")
                st.rerun()
            else:
                st.error(f"Kunde inte spara: {msg}")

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
            "Värde (SEK)": 0.0,
            "Variant": "C",
            "Skick": "NM",
            "Namn": "",
            "Bild": "",
            "ReleaseDate": "",
            "SetName": "",
            "Färg": [],
        }.items():
            if col not in df.columns:
                df[col] = default if not isinstance(default, list) else [[] for _ in range(len(df))]

        df["Antal"] = pd.to_numeric(df["Antal"], errors="coerce").fillna(1).astype(int)
        df["Köpt för (EUR)"] = pd.to_numeric(df["Köpt för (EUR)"], errors="coerce").fillna(0.0)
        df["Köpt för (SEK)"] = pd.to_numeric(df["Köpt för (SEK)"], errors="coerce").fillna(0.0)
        df["Värde (EUR)"] = pd.to_numeric(df["Värde (EUR)"], errors="coerce").fillna(0.0)
        df["Värde (SEK)"] = pd.to_numeric(df["Värde (SEK)"], errors="coerce").fillna(
            df["Värde (EUR)"] * eur_to_sek
        ).round(2)
        df["FärgLista"] = df["Färg"].apply(normalize_colors)

        def render_filter_row(
            label: str,
            options: List[str],
            state_key: str,
            toggle_key: str,
            format_func=None,
        ) -> List[str]:
            if not options:
                return []

            ver_key = f"{state_key}_ver"
            if ver_key not in st.session_state:
                st.session_state[ver_key] = 0

            if state_key not in st.session_state:
                st.session_state[state_key] = list(options)
            else:
                st.session_state[state_key] = [x for x in st.session_state[state_key] if x in options]

            widget_key = f"pills_{state_key}_v{st.session_state[ver_key]}"

            col_pills, col_toggle = st.columns([11, 1.4], vertical_alignment="center")
            with col_pills:
                if hasattr(st, "pills"):
                    selected = st.pills(
                        label,
                        options=options,
                        selection_mode="multi",
                        default=st.session_state[state_key],
                        format_func=format_func or (lambda x: x),
                        key=widget_key,
                        label_visibility="collapsed",
                    )
                    st.session_state[state_key] = list(selected or [])
                else:
                    selected = st.multiselect(
                        label,
                        options=options,
                        default=st.session_state[state_key],
                        format_func=format_func or (lambda x: x),
                        key=f"ms_{state_key}_v{st.session_state[ver_key]}",
                        label_visibility="collapsed",
                    )
                    st.session_state[state_key] = list(selected)

            with col_toggle:
                all_selected = len(st.session_state[state_key]) == len(options)
                btn_label = "Rensa" if all_selected else "Alla"
                if st.button(btn_label, key=toggle_key, use_container_width=True):
                    st.session_state[state_key] = [] if all_selected else list(options)
                    st.session_state[ver_key] += 1
                    st.rerun()

            return st.session_state[state_key]

        # --- FILTERRAD 1: FÄRGER ---
        active_colors_list = render_filter_row(
            "Färger",
            OP_COLORS,
            state_key="filter_colors",
            toggle_key="flt_col_toggle_all",
            format_func=lambda c: f"{COLOR_EMOJIS[c]} {c}",
        )

        # --- FILTERRAD 2: SET (BARA REGISTRERADE) ---
        registered_sets = sorted(df["SetBet"].dropna().unique().tolist()) if "SetBet" in df.columns else []
        active_sets_list = render_filter_row(
            "Set",
            registered_sets,
            state_key="filter_sets",
            toggle_key="flt_set_toggle_all",
        )

        # --- FILTERRAD 3: VARIANTER ---
        present_variants = sorted(df["Variant"].dropna().astype(str).unique().tolist())
        registered_variants = [v for v in DEFAULT_VARIANTS if v in present_variants] + [
            v for v in present_variants if v not in DEFAULT_VARIANTS
        ]
        variant_options = registered_variants or DEFAULT_VARIANTS
        active_variants_list = render_filter_row(
            "Varianter",
            variant_options,
            state_key="filter_variants",
            toggle_key="flt_var_toggle_all",
        )

        # --- VYVÄXLARE (MOBILKORT / TABELL) ---
        view_mode = st.radio("Vy", ["📱 Mobilkort", "🖥️ Tabell"], horizontal=True, key="collection_view_mode")

        # --- APPLICERA FILTER ---
        filtered = df.copy()

        if registered_sets:
            if not active_sets_list:
                filtered = filtered.iloc[0:0]
            elif "SetBet" in filtered.columns:
                filtered = filtered[filtered["SetBet"].isin(active_sets_list)]

        active_colors = set(active_colors_list)
        if len(active_colors) == 0:
            filtered = filtered.iloc[0:0]
        elif len(active_colors) < len(OP_COLORS) and "FärgLista" in filtered.columns:
            filtered = filtered[filtered["FärgLista"].apply(lambda cols: any(c in active_colors for c in cols))]

        if variant_options and not filtered.empty:
            if not active_variants_list:
                filtered = filtered.iloc[0:0]
            elif "Variant" in filtered.columns:
                filtered = filtered[filtered["Variant"].isin(active_variants_list)]

        sort_cols = [c for c in ["ReleaseDate", "SetBet", "Kod"] if c in filtered.columns]
        if sort_cols and not filtered.empty:
            filtered = filtered.sort_values(by=sort_cols)

        # --- SUMMERING ---
        tot_cards = int(filtered["Antal"].sum()) if not filtered.empty else 0
        tot_bought_eur = (filtered["Köpt för (EUR)"] * filtered["Antal"]).sum() if not filtered.empty else 0.0
        tot_bought_sek = (filtered["Köpt för (SEK)"] * filtered["Antal"]).sum() if not filtered.empty else 0.0
        tot_val_eur = (filtered["Värde (EUR)"] * filtered["Antal"]).sum() if not filtered.empty else 0.0
        tot_val_sek = (filtered["Värde (SEK)"] * filtered["Antal"]).sum() if not filtered.empty else 0.0

        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Antal kort", f"{tot_cards}")
        m2.metric("Totalt köpt", f"{tot_bought_eur:.2f} €", f"{tot_bought_sek:.2f} kr")
        m3.metric("Totalt värde", f"{tot_val_eur:.2f} €", f"{tot_val_sek:.2f} kr")
        m4.metric("Vinst / Förlust", f"{(tot_val_eur - tot_bought_eur):.2f} €", f"{(tot_val_sek - tot_bought_sek):.2f} kr")

        st.divider()

        if filtered.empty:
            st.info("Inga kort matchar dina valda filter.")
        elif view_mode == "🖥️ Tabell":
            display_cols = [
                c for c in [
                    "Kod", "Namn", "SetBet", "SetName", "Variant", "Skick",
                    "Antal", "Köpt för (EUR)", "Köpt för (SEK)", "Värde (EUR)", "Värde (SEK)",
                ] if c in filtered.columns
            ]
            st.dataframe(filtered[display_cols], hide_index=True, use_container_width=True)
        else:
            for _, row in filtered.iterrows():
                cid = str(row.get("_id", ""))
                with st.container(border=True):
                    c_img, c_info = st.columns([0.7, 2.5])
                    with c_img:
                        render_card_image(row.get("Bild", ""), use_container_width=True)
                    with c_info:
                        top_left, top_right = st.columns([4, 1])
                        with top_left:
                            title = f"**{row.get('Kod', '')}**"
                            if row.get("Namn"):
                                title += f" — {row['Namn']}"
                            st.markdown(title)
                            color_badges = " ".join(COLOR_EMOJIS[c] for c in row["FärgLista"])
                            meta = (
                                f"{row.get('SetName', row.get('SetBet', ''))} ({row.get('ReleaseDate', '-')}) • "
                                f"{row.get('Variant', 'C')} • {row.get('Skick', 'NM')}"
                            )
                            if color_badges:
                                meta = f"{color_badges} • {meta}"
                            st.caption(meta)

                        with top_right:
                            with st.popover("✏️", use_container_width=True):
                                st.markdown(f"**Redigera {row.get('Kod', '')}**")
                                e_name = st.text_input(
                                    "Namn",
                                    value=str(row.get("Namn", "")),
                                    placeholder="T.ex. Monkey.D.Luffy",
                                    key=f"ename_{cid}",
                                )
                                e_qty = st.number_input(
                                    "Antal", min_value=1, step=1, value=int(row["Antal"]), key=f"eqty_{cid}"
                                )
                                cur_var = row.get("Variant", "C")
                                var_options = (
                                    DEFAULT_VARIANTS
                                    if cur_var in DEFAULT_VARIANTS
                                    else [cur_var] + DEFAULT_VARIANTS
                                )
                                e_var = st.selectbox(
                                    "Variant",
                                    options=var_options,
                                    index=var_options.index(cur_var),
                                    key=f"evar_{cid}",
                                )
                                e_colors = st.multiselect(
                                    "Färg(er)", options=OP_COLORS, default=row["FärgLista"], key=f"ecol_{cid}"
                                )
                                e_cond = st.selectbox(
                                    "Skick",
                                    options=DEFAULT_CONDITIONS,
                                    index=DEFAULT_CONDITIONS.index(row.get("Skick", "NM"))
                                    if row.get("Skick", "NM") in DEFAULT_CONDITIONS
                                    else 0,
                                    key=f"econd_{cid}",
                                )
                                e_img = st.text_input(
                                    "Bild-URL", value=str(row.get("Bild", "")), key=f"eimg_{cid}"
                                )

                                st.markdown("---")
                                buy_cur = st.radio(
                                    "Ange **Köpt för** i:", ["EUR", "SEK"], horizontal=True, key=f"bcur_{cid}"
                                )
                                if buy_cur == "EUR":
                                    e_buy_eur = st.number_input(
                                        "Köpt för (EUR)", min_value=0.0, step=0.5, format="%.2f",
                                        value=float(row["Köpt för (EUR)"]), key=f"beur_{cid}"
                                    )
                                    e_buy_sek = round(e_buy_eur * eur_to_sek, 2)
                                    st.caption(f"Blir **{e_buy_sek:.2f} kr** (låses vid sparning)")
                                else:
                                    e_buy_sek = st.number_input(
                                        "Köpt för (SEK)", min_value=0.0, step=5.0, format="%.2f",
                                        value=float(row["Köpt för (SEK)"]), key=f"bsek_{cid}"
                                    )
                                    e_buy_eur = round(e_buy_sek / eur_to_sek, 2) if eur_to_sek else 0.0
                                    st.caption(f"Blir **{e_buy_eur:.2f} €** (låses vid sparning)")

                                st.markdown("---")
                                val_cur = st.radio(
                                    "Ange **Värde** i:", ["EUR", "SEK"], horizontal=True, key=f"vcur_{cid}"
                                )
                                if val_cur == "EUR":
                                    e_val_eur = st.number_input(
                                        "Värde (EUR)", min_value=0.0, step=0.5, format="%.2f",
                                        value=float(row["Värde (EUR)"]), key=f"veur_{cid}"
                                    )
                                    e_val_sek = round(e_val_eur * eur_to_sek, 2)
                                    st.caption(f"≈ **{e_val_sek:.2f} kr** (nuvarande kurs)")
                                else:
                                    e_val_sek = st.number_input(
                                        "Värde (SEK)", min_value=0.0, step=5.0, format="%.2f",
                                        value=float(row["Värde (SEK)"]), key=f"vsek_{cid}"
                                    )
                                    e_val_eur = round(e_val_sek / eur_to_sek, 2) if eur_to_sek else 0.0
                                    st.caption(f"≈ **{e_val_eur:.2f} €** (nuvarande kurs)")

                                if st.button("💾 Spara kort", type="primary", use_container_width=True, key=f"save_{cid}"):
                                    code_str = str(row.get("Kod", "")).strip()
                                    clean_name = e_name.strip()
                                    new_img = e_img.strip()
                                    old_img = str(row.get("Bild", "")).strip()
                                    final_img = old_img
                                    img_status = ""

                                    if new_img != old_img:
                                        final_img = new_img
                                        if has_github_secrets() and new_img:
                                            img_bytes, err = fetch_image_bytes(new_img)
                                            if img_bytes:
                                                ok_img, msg_img = mirror_image_to_github(
                                                    code_str, img_bytes, overwrite=True
                                                )
                                                if ok_img:
                                                    final_img = github_raw_image_url(code_str)
                                                    fetch_image_bytes.clear()
                                                    img_status = f"Bild speglad ({msg_img})"
                                                else:
                                                    img_status = f"Bildspegling misslyckades: {msg_img}"
                                            else:
                                                img_status = f"Kunde inte hämta bild ({err})"

                                    for orig in collection:
                                        if str(orig.get("_id", "")) == cid:
                                            base_c = str(orig.get("BasKod") or parse_onepiece_code(code_str)[4])
                                            orig["Namn"] = clean_name
                                            orig["Antal"] = int(e_qty)
                                            orig["Variant"] = e_var
                                            orig["Färg"] = e_colors
                                            orig["Skick"] = e_cond
                                            orig["Bild"] = final_img
                                            orig["Köpt för (EUR)"] = round(float(e_buy_eur), 2)
                                            orig["Köpt för (SEK)"] = round(float(e_buy_sek), 2)
                                            orig["Värde (EUR)"] = round(float(e_val_eur), 2)
                                            orig["Värde (SEK)"] = round(float(e_val_sek), 2)
                                            orig["Google Sök"] = generate_cardmarket_search_url(base_c, clean_name)
                                            break

                                    ok, msg = save_json_data(
                                        COLLECTION_FILE, collection, f"Redigerade {code_str or cid}"
                                    )
                                    st.session_state[f"last_save_msg_{cid}"] = (
                                        ok,
                                        f"{msg}" + (f" • {img_status}" if img_status else ""),
                                    )
                                    if ok:
                                        st.session_state.op_collection = collection
                                        st.session_state.pop(f"eimg_{cid}", None)
                                        st.session_state.pop(f"ename_{cid}", None)
                                        st.rerun()
                                    else:
                                        st.error(f"Kunde inte spara JSON: {msg}")

                                st.divider()
                                confirm_del_card = st.checkbox(
                                    "Bekräfta radering av kort",
                                    key=f"confirm_del_card_{cid}",
                                )
                                if st.button(
                                    "🗑️ Radera kort",
                                    use_container_width=True,
                                    disabled=not confirm_del_card,
                                    key=f"del_card_{cid}",
                                ):
                                    code_str = str(row.get("Kod", "")).strip()
                                    img_msg = "Ingen GitHub-synk"
                                    if has_github_secrets():
                                        ok_gh, img_msg = delete_github_image(code_str)
                                        if not ok_gh:
                                            st.session_state.pop(f"confirm_del_card_{cid}", None)
                                            st.session_state[f"last_save_msg_{cid}"] = (
                                                False,
                                                f"Kunde inte radera bild på GitHub: {img_msg}",
                                            )
                                            st.rerun()

                                    updated_collection = [
                                        orig for orig in collection if str(orig.get("_id", "")) != cid
                                    ]
                                    ok, msg = save_json_data(
                                        COLLECTION_FILE,
                                        updated_collection,
                                        f"Raderade kort {code_str or cid}",
                                    )
                                    fetch_image_bytes.clear()
                                    for k in (
                                        f"ename_{cid}",
                                        f"eqty_{cid}",
                                        f"evar_{cid}",
                                        f"ecol_{cid}",
                                        f"econd_{cid}",
                                        f"eimg_{cid}",
                                        f"bcur_{cid}",
                                        f"beur_{cid}",
                                        f"bsek_{cid}",
                                        f"vcur_{cid}",
                                        f"veur_{cid}",
                                        f"vsek_{cid}",
                                        f"confirm_del_card_{cid}",
                                        f"last_save_msg_{cid}",
                                    ):
                                        st.session_state.pop(k, None)

                                    if ok:
                                        st.session_state.op_collection = updated_collection
                                        st.rerun()
                                    else:
                                        st.error(f"Kunde inte spara JSON: {msg}")

                                if f"last_save_msg_{cid}" in st.session_state:
                                    ok_prev, txt_prev = st.session_state[f"last_save_msg_{cid}"]
                                    (st.success if ok_prev else st.warning)(txt_prev)

                        st.write(
                            f"Antal: **{row['Antal']}** | "
                            f"Köpt: **{row['Köpt för (EUR)']:.2f} €** ({row['Köpt för (SEK)']:.0f} kr) | "
                            f"Värde: **{row['Värde (EUR)']:.2f} €** ({row['Värde (SEK)']:.0f} kr)"
                        )
                        if row.get("Google Sök"):
                            st.link_button("🔍 Sök på Cardmarket", row["Google Sök"])

# ==============================================================================
# FLIK 2: SNABB-REGISTRERING
# ==============================================================================
with tab2:
    st.subheader("⚡ Snabb-registrering")
    st.caption(
        "Skriv kortkod som `OP16-054`, `OP16-006P` (Promo) eller `OP16-098AA` (Alternate Art). "
        "För AA/Promo kan du klistra in egen bild-URL nedan."
    )

    if "_reset_reg_form" in st.session_state:
        prefix = st.session_state.pop("_reset_reg_form")
        st.session_state["reg_code"] = prefix
        st.session_state["reg_override_img"] = ""
        st.session_state["reg_name"] = ""
        st.session_state["reg_colors"] = []
        st.session_state["last_parsed_suffix"] = ""

    if "reg_name" not in st.session_state:
        st.session_state["reg_name"] = ""
    if "reg_colors" not in st.session_state:
        st.session_state["reg_colors"] = []
    if "reg_cond" not in st.session_state:
        st.session_state["reg_cond"] = DEFAULT_CONDITIONS[0]
    if "reg_qty" not in st.session_state:
        st.session_state["reg_qty"] = 1

    raw_code = st.text_input("Kortkod", placeholder="T.ex. OP16-054, OP16-006P eller OP16-098AA", key="reg_code")
    set_bet, card_nr, suffix, full_code, base_code = parse_onepiece_code(raw_code)
    set_info = find_set_info(sets_db, set_bet) if set_bet else {}
    auto_img_url = build_image_url(set_info, base_code) if base_code and set_bet else ""

    # Auto-föreslå variant när suffix ändras (t.ex. AA eller P), utan att låsa användarens val
    if "last_parsed_suffix" not in st.session_state:
        st.session_state.last_parsed_suffix = ""
    auto_var = suggested_variant_from_suffix(suffix)
    if suffix != st.session_state.last_parsed_suffix:
        st.session_state.last_parsed_suffix = suffix
        if auto_var in DEFAULT_VARIANTS:
            st.session_state["reg_variant"] = auto_var

    override_img = st.text_input(
        "Egen bild-URL (rekommenderas för AA/Promo/SP — klistra in bildlänken här)",
        value="",
        key="reg_override_img",
    )
    preview_img_url = override_img.strip() or auto_img_url

    if raw_code:
        p_img, p_meta = st.columns([0.8, 2.5])
        with p_img:
            if preview_img_url:
                render_card_image(preview_img_url, caption=full_code, width=140)
        with p_meta:
            if set_info:
                extra = f" • Suffix `{suffix}`" if suffix else ""
                st.success(f"Matchade **{set_info.get('SetName')}** ({set_bet}) — Släppt: {set_info.get('ReleaseDate', '-')}{extra}")
            elif set_bet:
                st.warning(f"Koden tolkades som **{full_code}**, men setet **{set_bet}** finns inte i `onepiece_sets.json`.")
            else:
                st.warning("Kunde inte tolka koden. Använd formatet t.ex. `OP16-054` eller `OP16-098AA`.")
            if suffix and not override_img.strip():
                st.info(f"Tips: **{full_code}** har suffix `{suffix}` – klistra in egen bild-URL ovan så den inte får standardkortets bild.")

    c1, c2, c3, c4, c5 = st.columns([1.8, 1.4, 1.1, 0.9, 0.7])
    with c1:
        reg_name = st.text_input("Kortnamn (valfritt)", placeholder="T.ex. Monkey.D.Luffy", key="reg_name")
    with c2:
        reg_colors = st.multiselect("Färg(er)", options=OP_COLORS, key="reg_colors")
    with c3:
        reg_variant = st.selectbox("Variant", DEFAULT_VARIANTS, key="reg_variant")
    with c4:
        reg_cond = st.selectbox("Skick", DEFAULT_CONDITIONS, key="reg_cond")
    with c5:
        reg_qty = st.number_input("Antal", min_value=1, step=1, key="reg_qty")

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
        v_sek = st.number_input("Värde (SEK)", min_value=0.0, step=5.0, format="%.2f", key="op_varde_sek", on_change=sync_v_sek)

    if st.button("➕ Lägg till kort", type="primary", use_container_width=True):
        if not set_bet or not full_code:
            st.warning("Fyll i en giltig kortkod (t.ex. `OP16-054` eller `OP16-098AA`).")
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
                "BasKod": base_code,
                "Suffix": suffix,
                "SetBet": set_bet,
                "Kortnr.": card_nr,
                "SetName": set_info.get("SetName", ""),
                "ReleaseDate": set_info.get("ReleaseDate", ""),
                "Namn": reg_name.strip(),
                "Färg": reg_colors,
                "Variant": reg_variant,
                "Skick": reg_cond,
                "Antal": int(reg_qty),
                "Köpt för (EUR)": round(k_eur, 2),
                "Köpt för (SEK)": round(k_sek, 2),
                "Värde (EUR)": round(v_eur, 2),
                "Värde (SEK)": round(v_sek, 2),
                "Bild": final_img,
                "Google Sök": generate_cardmarket_search_url(base_code, reg_name.strip()),
            }
            collection.append(new_card)
            ok, msg = save_json_data(COLLECTION_FILE, collection, f"Lade till {full_code}")
            if ok:
                st.session_state.op_collection = collection
                if set_bet not in st.session_state.get("filter_sets", []):
                    st.session_state.setdefault("filter_sets", []).append(set_bet)
                st.session_state["_reset_reg_form"] = f"{set_bet}-" if set_bet else ""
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
                safe_code = sanitize_code(code)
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
                    set_bet_c, card_nr_c, suffix_c, _, base_c = parse_onepiece_code(safe_code)
                    source_url = card.get("Bild") or build_image_url(
                        find_set_info(sets_db, card.get("SetBet") or set_bet_c),
                        card.get("BasKod") or base_c,
                    )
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
