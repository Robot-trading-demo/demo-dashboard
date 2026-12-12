from datetime import datetime, timedelta
import json
import os
import pandas as pd
import streamlit as st
from pytz import timezone
import time
import logging
import requests

from alpaca.trading.client import TradingClient
from alpaca.data.historical import CryptoHistoricalDataClient, StockHistoricalDataClient
from alpaca.data.requests import (
    CryptoBarsRequest,
    CryptoLatestTradeRequest,
    StockLatestTradeRequest,
)
from alpaca.data.timeframe import TimeFrame
import warnings

if "_memo_ttl15" not in globals() and "st" in globals():
    @st.cache_data(ttl=15, show_spinner=False)
    def _memo_ttl15(key: str, payload_json: str):
        return payload_json


if "_cached_get_json_ttl8" not in globals() and "st" in globals() and "requests" in globals():
    @st.cache_data(ttl=8, show_spinner=False)
    def _cached_get_json_ttl8(url: str, timeout_sec: float = 3.0):
        r = requests.get(url, timeout=timeout_sec)
        return r.status_code, r.text


if "_req_get_cache_ttl6" not in globals() and "st" in globals() and "requests" in globals():
    @st.cache_data(ttl=6, show_spinner=False)
    def _req_get_cache_ttl6(url: str, timeout_sec: float = 3.0):
        r = requests.get(url, timeout=timeout_sec)
        return r.status_code, r.text


BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def _lire_secret_patch(cle: str, defaut: str = "") -> str:
    try:
        if "st" in globals() and hasattr(st, "secrets") and cle in st.secrets:
            val = st.secrets[cle]
            if val is not None and str(val).strip() != "":
                return str(val).strip()
    except Exception:
        pass
    env_val = os.getenv(cle, defaut)
    return str(env_val).strip() if env_val is not None else defaut


def _charger_cfg_comptes_patch() -> dict:
    cfg_path = globals().get("FICHIER_CONFIG_COMPTES") or os.path.join(BASE_DIR, "comptes_alpaca_config.json")
    if os.path.exists(cfg_path):
        try:
            with open(cfg_path, "r", encoding="utf-8") as f_cfg:
                data_cfg = json.load(f_cfg)
            if isinstance(data_cfg, dict):
                return data_cfg
        except Exception:
            pass
    return {}


def _resoudre_creds_compte_patch(compte_id: str = "compte_1") -> tuple[str, str, str, bool]:
    cid = str(compte_id or "compte_1").strip()
    cfg = _charger_cfg_comptes_patch()
    comptes_cfg = cfg.get("comptes", {}) if isinstance(cfg.get("comptes"), dict) else {}
    cinfo = comptes_cfg.get(cid, {}) if isinstance(comptes_cfg.get(cid), dict) else {}

    cle = str(cinfo.get("api_key") or "").strip()
    secret = str(cinfo.get("secret_key") or "").strip()
    mode_cfg = str(cinfo.get("mode", "paper")).strip().lower()
    paper = (mode_cfg != "live")
    base_url_cfg = str(cinfo.get("base_url") or "").strip()

    if not cle or not secret:
        cle = cle or _lire_secret_patch("ALPACA_API_KEY", globals().get("ALPACA_API_KEY") or "")
        secret = secret or _lire_secret_patch("ALPACA_SECRET_KEY", globals().get("ALPACA_SECRET_KEY") or "")
        mode_env_1 = _lire_secret_patch("ALPACA_MODE", _lire_secret_patch("ALPACA_PAPER", ""))
        if mode_env_1:
            paper = mode_env_1.lower() not in ("live", "false", "0")

    if base_url_cfg:
        base_url = base_url_cfg.rstrip("/")
        if "paper-api" in base_url:
            paper = True
        elif "api.alpaca.markets" in base_url:
            paper = False
    else:
        base_url = "https://api.alpaca.markets" if not paper else "https://paper-api.alpaca.markets"

    return cle, secret, base_url, paper


logging.getLogger("streamlit.runtime.scriptrunner_utils.script_run_context").setLevel(logging.ERROR)
logging.getLogger("streamlit.runtime.scriptrunner.script_run_context").setLevel(logging.ERROR)

hide_streamlit_style = """
    <style>
    #MainMenu {visibility: hidden;}
    footer {visibility: hidden;}
    header {visibility: hidden;}
    [data-stale="true"],
    .stApp [data-testid="stVerticalBlock"] > div[style*="opacity"],
    .element-container[style*="opacity"] {
        opacity: 1 !important;
        filter: none !important;
        transition: none !important;
    }
    .agent-card {
        background: rgba(128, 128, 128, 0.08);
        border: 1px solid rgba(128, 128, 128, 0.22);
        border-radius: 10px;
        padding: 14px 16px;
        margin-bottom: 12px;
    }
    .agent-badge {
        display: inline-block;
        padding: 2px 9px;
        border-radius: 999px;
        font-size: 0.78rem;
        font-weight: 600;
        background: rgba(59, 130, 246, 0.16);
        margin-left: 6px;
    }
    </style>
"""

warnings.filterwarnings("ignore", category=UserWarning, message=".*missing ScriptRunContext.*")
warnings.filterwarnings("ignore", category=DeprecationWarning, message=".*portfolio_value is deprecated.*")

# ==========================================
# --- BLOC 1 : Configuration de la page ---
# ==========================================
st.set_page_config(
    page_title="Démo Robot Trading - Slots & Agents",
    page_icon="🤖",
    layout="wide",
    initial_sidebar_state="expanded",
)
st.markdown(hide_streamlit_style, unsafe_allow_html=True)

_vps_api_url = _lire_secret_patch("VPS_API_URL", "").rstrip("/")
_bridge_token = _lire_secret_patch("API_BRIDGE_TOKEN", "")

# ==========================================
# --- BLOC 2 : Paramètres, Clés API et Slots ---
# ==========================================
ALPACA_API_KEY = _lire_secret_patch("ALPACA_API_KEY", "")
ALPACA_SECRET_KEY = _lire_secret_patch("ALPACA_SECRET_KEY", "")
ALPACA_BASE_URL = _lire_secret_patch("ALPACA_BASE_URL", "https://paper-api.alpaca.markets")

FICHIER_TRANSACTIONS = os.path.join(BASE_DIR, "transactions-jour.json")
FICHIER_TRANSACTIONS_MEMOIRE = os.path.join(BASE_DIR, "transactions_memoire.json")
FICHIER_SYSTEME_ETAT = os.path.join(BASE_DIR, "systeme_etat.json")
FICHIER_FORCE_ANALYSE = os.path.join(BASE_DIR, "forcer_analyse.json")
FICHIER_LOGS_DECISIONS = os.path.join(BASE_DIR, "logs_decisions.txt")
FICHIER_ETAT_SLOTS = os.path.join(BASE_DIR, "etat_slots.json")
FICHIER_ETAT_ANTI_CRISE = os.path.join(BASE_DIR, "etat_mode_anti_crise.json")
FICHIER_OBSERVATIONS_SANS_TRADE = os.path.join(BASE_DIR, "observations_sans_trade.json")
FICHIER_SUIVI_CYCLES_VENTE = os.path.join(BASE_DIR, "suivi_cycles_vente_atteinte.json")
FICHIER_README_TECHNIQUE = os.path.join(BASE_DIR, "README.md")

URL_API_VPS_BASE = _lire_secret_patch("URL_API_VPS_BASE", _vps_api_url or "http://37.59.105.111:5000").rstrip("/")
URL_API_DECISIONS_VPS = _lire_secret_patch("URL_API_DECISIONS_VPS", f"{URL_API_VPS_BASE}/api/decisions")
URL_API_JEU_VPS = _lire_secret_patch("URL_API_JEU_VPS", f"{URL_API_VPS_BASE}/api/jeu")
URL_API_OBSERVATIONS_VPS = _lire_secret_patch("URL_API_OBSERVATIONS_VPS", f"{URL_API_VPS_BASE}/api/observations-sans-trade")
URL_API_SUIVI_VENTES_VPS = _lire_secret_patch("URL_API_SUIVI_VENTES_VPS", f"{URL_API_VPS_BASE}/api/suivi-cycles-vente")
URL_API_OBS_SANS_TRADE_VPS = _lire_secret_patch("URL_API_OBS_SANS_TRADE_VPS", f"{URL_API_VPS_BASE}/api/observations-sans-trade")


def _resoudre_url_vps_publique(chemin: str) -> str:
    try:
        base = (
            _vps_api_url
            or _lire_secret_patch("VPS_API_URL", "")
            or _lire_secret_patch("API_VPS_URL", "")
            or _lire_secret_patch("URL_API_VPS_BASE", "")
            or URL_API_VPS_BASE
        ).rstrip("/")
        if base and not any(h in base for h in ("127.0.0.1", "localhost", "0.0.0.0")):
            if not chemin.startswith("/"):
                chemin = "/" + chemin
            return base + chemin
    except Exception:
        pass
    return ""


def _est_sur_streamlit_cloud() -> bool:
    try:
        return os.path.exists("/mount/src") or ("STREAMLIT_SHARING_MODE" in os.environ)
    except Exception:
        return False


def _req_get_memo(url: str, timeout_sec: float = 3.0):
    try:
        code, txt = _cached_get_json_ttl8(url, timeout_sec)
        return type("RespMemo", (), {
            "status_code": code,
            "text": txt,
            "json": lambda self: json.loads(self.text),
        })()
    except Exception:
        return requests.get(url, timeout=timeout_sec)


def _creer_clients_donnees_alpaca():
    _k, _s, _, _ = _resoudre_creds_compte_patch("compte_1")
    _crypto = CryptoHistoricalDataClient(_k, _s) if (_k and _s) else None
    _stock = StockHistoricalDataClient(_k, _s) if (_k and _s) else None
    return _crypto, _stock


crypto_data_client, stock_client = _creer_clients_donnees_alpaca()
stock_data_client = stock_client


def get_trading_client():
    try:
        _cle, _secret, _, _paper = _resoudre_creds_compte_patch("compte_1")
        if not _cle or not _secret:
            return None
        return TradingClient(api_key=_cle, secret_key=_secret, paper=_paper)
    except Exception:
        return None


SLOTS_CONFIG_DEFAUT = [
    {"Slot": "Slot 1 (ETH)", "Poche": "Crypto", "Actif": "ETH", "TickerAlpaca": "ETH/USD", "Mode": "TRADING", "Poids": 3/11},
    {"Slot": "Slot 2 (SOL)", "Poche": "Crypto", "Actif": "SOL", "TickerAlpaca": "SOL/USD", "Mode": "TRADING", "Poids": 3/11},
    {"Slot": "Slot 3 (BTC)", "Poche": "Crypto", "Actif": "BTC", "TickerAlpaca": "BTC/USD", "Mode": "SURVEILLANCE", "Poids": 0},
    {"Slot": "Slot 4 (USD)", "Poche": "S&P 500 / Devises", "Actif": "USD", "TickerAlpaca": "SPY", "Mode": "TRADING", "Poids": 1/11},
    {"Slot": "Slot 5 (GBP)", "Poche": "S&P 500 / Devises", "Actif": "GBP", "TickerAlpaca": "FXB", "Mode": "TRADING", "Poids": 1/11},
    {"Slot": "Slot 6 (CHF)", "Poche": "S&P 500 / Devises", "Actif": "CHF", "TickerAlpaca": "FXF", "Mode": "TRADING", "Poids": 1/11},
    {"Slot": "Slot 7 (Or - XAU)", "Poche": "Métaux & Macro", "Actif": "Or", "TickerAlpaca": "GLD", "Mode": "TRADING", "Poids": 1/11},
    {"Slot": "Slot 8 (Argent - XAG)", "Poche": "Métaux & Macro", "Actif": "Argent", "TickerAlpaca": "SLV", "Mode": "TRADING", "Poids": 1/11},
    {"Slot": "Slot 9 (Platine - XPT)", "Poche": "Métaux & Macro", "Actif": "Platine", "TickerAlpaca": "PPLT", "Mode": "TRADING", "Poids": 1/11},
    {"Slot": "Slot 10 (Palladium - PALL)", "Poche": "Métaux & Macro", "Actif": "Palladium", "TickerAlpaca": "PALL", "Mode": "TRADING", "Poids": 1/11},
    {"Slot": "Slot 11 (USO - Pétrole)", "Poche": "Métaux & Macro", "Actif": "USO", "TickerAlpaca": "USO", "Mode": "TRADING", "Poids": 1/11},
]

SLOTS_CONFIG_ANTI_CRISE_DASH = [
    {"Slot": "Slot Anti-Crise (MSTR)", "Poche": "Anti-Crise (MSTR / DOGE)", "Actif": "MSTR", "TickerAlpaca": "MSTR", "Mode": "TRADING", "Poids": 1/11, "AntiCrise": True},
    {"Slot": "Slot Anti-Crise (DOGE)", "Poche": "Anti-Crise (MSTR / DOGE)", "Actif": "DOGE", "TickerAlpaca": "DOGE/USD", "Mode": "TRADING", "Poids": 1/11, "AntiCrise": True},
]

# ==========================================
# --- BLOC 3 : Fonctions Utilitaires & API ---
# ==========================================
def charger_json(chemin, valeur_defaut=None):
    if valeur_defaut is None:
        valeur_defaut = []
    if os.path.exists(chemin):
        try:
            with open(chemin, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return valeur_defaut


def charger_readme_technique() -> tuple[str, str]:
    if os.path.exists(FICHIER_README_TECHNIQUE):
        try:
            with open(FICHIER_README_TECHNIQUE, "r", encoding="utf-8") as f:
                contenu = f.read().strip()
            if contenu:
                return contenu, FICHIER_README_TECHNIQUE
        except Exception:
            pass
    readme_repli = """# Quantitative & Multi-Agent Trading System

Architecture logicielle modulaire orientée exécution quantitative, analyse multi-agents, apprentissage continu, observabilité et supervision temps réel.

## Architecture globale

- **Moteur d'exécution & supervision (Worker)** : boucle asynchrone/threadée orchestrant l'analyse de marché, la gestion du risque, le routage d'ordres, la mesure de slippage, la journalisation rotative et l'exposition d'une API REST (Flask).
- **Couche API, RAG & Orchestration (Gateway)** : service FastAPI exposant des endpoints de monitoring et d'évaluation, un serveur d'outils standardisé (MCP / SSE), un graphe d'agents avec mémoire (LangGraph) et l'intégration de bases vectorielles / graphes (Qdrant, Neo4j).
- **Interface de supervision (Dashboard)** : application interactive (Streamlit) dédiée à la visualisation multi-poches, au suivi des positions, à l'analyse des performances nettes de frais, à l'inspection des régimes/observations, à l'observabilité/latence et aux contrôles opérationnels.

## Domaines techniques couverts

- **Ingénierie Python & Concurrence** : architecture multi-threads, synchronisation par verrous (`threading.Lock`), sérialisation JSON/JSONL, gestion d'environnement et configuration par variables/secrets.
- **Intégration de marchés & exécution** : connexion aux APIs de courtage et de données de marché (REST & SDK), gestion des ordres, contrôle de slippage, filtrage d'impulsions et de liquidité/poussières, et prise en compte des frais de transaction.
- **Systèmes multi-agents & décision quantitative** : évaluation multicritères (momentum, volatilité/ATR, régimes de marché, corrélations inter-marchés, seuils dynamiques, garde-fous anti-perte et suivi de cycles).
- **Apprentissage & évaluation** : suivi d'efficacité des signaux, analyse des cas hors-exécution (shadow/observations), évaluation post-clôture et boucles de ré-entraînement planifiées.
- **Observabilité, fiabilité & MLOps** : logs rotatifs multi-flux, suivi de latence HTTP, alertes critiques multi-canaux, mécanismes de repli/dégradation gracieuse, sauvegardes et contrôles de sécurité (kill-switch)."""
    return readme_repli, "Synthèse intégrée (README.md non trouvé sur disque)"


def rendre_onglet_readme_technique():
    st.subheader("📘 Architecture Technique & Compétences (README)")
    st.caption("Documentation technique destinée à l'évaluation de l'architecture logicielle, des choix d'ingénierie et des briques MLOps.")
    contenu_md, source_readme = charger_readme_technique()
    st.caption(f"Source chargée : `{source_readme}`")
    st.markdown(contenu_md)


def _recuperer_logs_distants_vps(worker_base_url: str, max_lignes: int = 12) -> dict:
    bases = []
    for cand in (
        worker_base_url,
        URL_API_VPS_BASE,
        _resoudre_url_vps_publique(""),
        _lire_secret_patch("VPS_API_URL", ""),
        _lire_secret_patch("URL_API_VPS_BASE", ""),
    ):
        b = str(cand or "").strip().rstrip("/")
        if b and not any(h in b for h in ("127.0.0.1", "localhost", "0.0.0.0")) and b not in bases:
            bases.append(b)
    for b in bases:
        try:
            resp = requests.get(f"{b}/api/logs", params={"max_lignes": int(max_lignes)}, timeout=3.0)
            if resp.status_code == 200:
                data = resp.json()
                if isinstance(data, dict):
                    return data
        except Exception:
            continue
    return {}


def _lire_queues_logs(base_dir: str, fichiers: list[str], max_lignes: int = 12, worker_base_url: str = "") -> dict[str, list[str]]:
    resultat = {}
    for nom in fichiers:
        chemin = os.path.join(base_dir, nom)
        if os.path.exists(chemin) and os.path.isfile(chemin) and os.path.getsize(chemin) > 0:
            try:
                with open(chemin, "r", encoding="utf-8", errors="replace") as f:
                    lignes = [ln.replace("\x00", "").rstrip("\r\n").strip() for ln in f.readlines()[-max_lignes:]]
                lignes = [ln for ln in lignes if ln]
                if lignes:
                    resultat[nom] = lignes[-max_lignes:]
            except Exception as exc:
                resultat[nom] = [f"Erreur lecture: {exc}"]

    distant = _recuperer_logs_distants_vps(worker_base_url or URL_API_VPS_BASE, max_lignes=max_lignes)
    queues_dist = distant.get("queues", {}) if isinstance(distant.get("queues"), dict) else {}
    for nom_d, lignes_d in queues_dist.items():
        if nom_d not in fichiers:
            continue
        if isinstance(lignes_d, list) and lignes_d:
            propres = [
                str(x).replace("\x00", "").strip()
                for x in lignes_d
                if str(x).replace("\x00", "").strip()
                and "Fichier non présent" not in str(x)
                and "(fichier vide)" not in str(x)
            ]
            if propres:
                resultat[nom_d] = propres[-max_lignes:]
    return resultat

def _lire_slippage_recent(chemin_jsonl: str, limite: int = 10, worker_base_url: str = "") -> list[dict]:
    rows = []
    if chemin_jsonl and os.path.exists(chemin_jsonl):
        try:
            with open(chemin_jsonl, "r", encoding="utf-8", errors="replace") as f:
                lignes = f.readlines()[-limite:]
            for ln in reversed(lignes):
                ln = ln.strip()
                if not ln:
                    continue
                try:
                    obj = json.loads(ln)
                    if isinstance(obj, dict):
                        rows.append({
                            "Horodatage": str(obj.get("timestamp") or obj.get("date") or obj.get("heure") or "—"),
                            "Actif": str(obj.get("actif") or obj.get("symbol") or "—"),
                            "Côté": str(obj.get("side") or obj.get("type") or "—"),
                            "Cours Signal": str(obj.get("cours_signal") or obj.get("prix_signal") or "—"),
                            "Prix Exécuté": str(obj.get("prix_execute") or obj.get("prix_exec") or "—"),
                            "Slippage %": str(obj.get("slippage_pct") or "—"),
                            "Slippage USD": str(obj.get("slippage_usd") or "—"),
                            "Urgence": str(obj.get("urgence") or "—"),
                        })
                except Exception:
                    continue
        except Exception:
            pass
    if not rows:
        distant = _recuperer_logs_distants_vps(worker_base_url or URL_API_VPS_BASE, max_lignes=limite)
        slip_dist = distant.get("slippage", [])
        if isinstance(slip_dist, list):
            rows = [r for r in slip_dist if isinstance(r, dict)][:limite]
    return rows


def _mesurer_latence_endpoints(urls_cibles: list[str], timeout_sec: float = 3.0) -> list[dict]:
    mesures = []
    for url in urls_cibles:
        if not url:
            continue
        t0 = time.perf_counter()
        statut = "Erreur"
        code_http = "—"
        try:
            resp = requests.get(url, timeout=timeout_sec)
            duree_ms = (time.perf_counter() - t0) * 1000.0
            code_http = str(resp.status_code)
            if resp.status_code == 200:
                statut = "OK"
            elif resp.status_code < 500:
                statut = "Réponse Client"
            else:
                statut = "Erreur Serveur"
        except requests.Timeout:
            duree_ms = (time.perf_counter() - t0) * 1000.0
            statut = "Timeout"
        except Exception as exc:
            duree_ms = (time.perf_counter() - t0) * 1000.0
            statut = f"Indisponible ({type(exc).__name__})"

        mesures.append({
            "Endpoint": url,
            "Statut": statut,
            "HTTP": code_http,
            "Latence (ms)": round(duree_ms, 1),
            "Seuil 1500 ms": "⚠️ Lent" if duree_ms > 1500.0 else "✅ Nominal",
        })
    return mesures


def rendre_observabilite_et_latence(base_dir: str = None, api_base_url: str = None, worker_base_url: str = None):
    dossier = base_dir or BASE_DIR
    api_url = (api_base_url or _lire_secret_patch("API_URL", "https://robot-trading-ala5.onrender.com")).rstrip("/")
    worker_url = (worker_base_url or URL_API_VPS_BASE).rstrip("/")

    st.subheader("📡 Observabilité & Latence Système")
    st.caption("Suivi des temps de réponse, état des flux de télémétrie, slippage d'exécution et journaux opérationnels.")

    col_ctrl1, col_ctrl2, col_ctrl3 = st.columns(3)
    with col_ctrl1:
        lancer_sonde = st.button("⚡ Mesurer la latence maintenant", key="btn_mesure_latence_obs", use_container_width=True)
    with col_ctrl2:
        nb_lignes_log = st.selectbox("Lignes de log affichées", options=[8, 15, 25], index=0, key="sel_nb_lignes_log_obs")
    with col_ctrl3:
        filtre_flux = st.selectbox(
            "Catégorie de journaux",
            options=["Tous les flux", "Worker & Exécution", "API & Décisions"],
            index=0,
            key="sel_cat_flux_obs",
        )

    endpoints_a_tester = []
    for u in (
        f"{worker_url}/api/decisions" if worker_url else "",
        f"{worker_url}/api/jeu" if worker_url else "",
        f"{api_url}/mlops/sante-complete" if api_url else "",
        f"{api_url}/mlops/risque" if api_url else "",
    ):
        if u and u not in endpoints_a_tester:
            endpoints_a_tester.append(u)

    if lancer_sonde or "obs_latence_cache" not in st.session_state:
        st.session_state["obs_latence_cache"] = _mesurer_latence_endpoints(endpoints_a_tester, timeout_sec=3.0)
        st.session_state["obs_latence_ts"] = datetime.now().strftime("%H:%M:%S")

    mesures = st.session_state.get("obs_latence_cache", [])
    ts_mesure = st.session_state.get("obs_latence_ts", "—")
    latences_ok = [m["Latence (ms)"] for m in mesures if isinstance(m.get("Latence (ms)"), (int, float)) and m.get("Statut") == "OK"]
    latence_moy = f"{sum(latences_ok) / len(latences_ok):.1f} ms" if latences_ok else "—"
    latence_max = f"{max(latences_ok):.1f} ms" if latences_ok else "—"
    nb_ok = sum(1 for m in mesures if m.get("Statut") == "OK")

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Endpoints OK", f"{nb_ok} / {len(mesures)}")
    m2.metric("Latence Moyenne (OK)", latence_moy)
    m3.metric("Latence Max (OK)", latence_max)
    m4.metric("Dernière Sonde", ts_mesure)

    if mesures:
        st.dataframe(pd.DataFrame(mesures), use_container_width=True, hide_index=True)

    st.markdown("---")
    st.markdown("### ⏱️ Politique de Latence, Cache & Timeouts")
    politique_rows = [
        {
            "Couche": "Gateway HTTP (FastAPI)",
            "Mécanisme": "Middleware X-Process-Time + alerte > 1.5s",
            "Cible / Seuil": "< 1500 ms (alerte au-delà)",
        },
        {
            "Dashboard (Streamlit)",
            "Mémoïsation @st.cache_data & @st.fragment",
            "TTL 6s / 8s / 10s / 15s / 60s selon criticité",
        },
        {
            "Worker (Exécution & Données)",
            "Session HTTP persistante + cache barres + timeouts",
            "Cache barres 45s | Timeouts réseau 3s à 15s",
        },
        {
            "Routage d'Ordres",
            "Suivi d'exécution & recotation d'ordres ouverts",
            "Boucle courte bornée & contrôle de slippage",
        },
    ]
    politique_rows_propres = [r for r in (politique_rows or []) if isinstance(r, dict)]
    if politique_rows_propres:
        st.dataframe(pd.DataFrame(politique_rows_propres), use_container_width=True, hide_index=True)
    else:
        st.info("Aucune donnée de politique de latence disponible pour le moment.")

    st.markdown("---")
    st.markdown("### 📉 Journal de Slippage d'Exécution")
    slippage_rows = _lire_slippage_recent(os.path.join(dossier, "journal_slippage.jsonl"), limite=10, worker_base_url=worker_url)
    if slippage_rows:
        st.dataframe(pd.DataFrame(slippage_rows), use_container_width=True, hide_index=True)
    else:
        st.info("Aucune entrée récente dans `journal_slippage.jsonl` sur cet environnement.")

    st.markdown("---")
    st.markdown("### 📜 Flux de Logs Rotatifs & Décisions")
    if filtre_flux == "Worker & Exécution":
        fichiers_cibles = ["logs_decisions.txt", "worker.log", "worker_general.log", "worker_orders.log", "worker_errors.log"]
    elif filtre_flux == "API & Décisions":
        fichiers_cibles = ["logs_decisions.txt", "flask_comptes.log", "api_general.log", "api_orders.log", "api_errors.log"]
    else:
        fichiers_cibles = [
            "logs_decisions.txt",
            "flask_comptes.log",
            "worker.log",
            "cloudflared.log",
            "worker_general.log",
            "worker_orders.log",
            "worker_errors.log",
            "api_general.log",
            "api_orders.log",
            "api_errors.log",
        ]

    queues = _lire_queues_logs(dossier, fichiers_cibles, max_lignes=int(nb_lignes_log), worker_base_url=worker_url)
    if not queues:
        st.info("Aucun journal actif disponible pour le moment.")
    for nom_f, lignes_f in queues.items():
        with st.expander(f"📄 {nom_f} (dernières {len(lignes_f)} lignes)", expanded=(nom_f in ("logs_decisions.txt", "worker.log", "worker_errors.log", "api_errors.log"))):
            st.code("\n".join(lignes_f), language="text")

    st.markdown("---")
    st.markdown("### 🚨 Canaux d'Alerte & État d'Urgence")
    etat_sys = charger_json(FICHIER_SYSTEME_ETAT, {})
    kill_actif = bool(etat_sys.get("kill_switch", False)) if isinstance(etat_sys, dict) else False
    raison_sys = etat_sys.get("raison", "—") if isinstance(etat_sys, dict) else "—"
    st.markdown(
        f"- **Événements critiques surveillés** : `CRASH_BOUCLE_PRINCIPALE`, `REJET_ORDRE_REPETE`, `PERTE_ACCES_API`, `KILL_SWITCH_OU_PERTE_JOURNALIERE`\n"
        f"- **Canaux configurés** : Telegram, Webhook, E-mail (SMTP)\n"
        f"- **État Kill-Switch local** : `{'VERROUILLÉ' if kill_actif else 'ARMÉ / NORMAL'}` — Motif : `{raison_sys}`"
    )


def formater_date_maj_courte(maj_str):
    s = str(maj_str or "").strip()
    if not s:
        return "En attente"
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M"):
        try:
            dt = datetime.strptime(s, fmt)
            return dt.strftime("%d/%m %H:%M")
        except Exception:
            pass
    if len(s) >= 16 and "-" in s[:10]:
        return f"{s[8:10]}/{s[5:7]} {s[11:16]}"
    return s[:11]


def _extraire_dict_obs_candidat(obj):
    if not isinstance(obj, dict) or not obj:
        return {}
    cles_obs = (
        "shadow_evalues",
        "faux_positifs_evites",
        "opportunites_manquees",
        "opportunites_nettes_manquees",
        "par_actif",
        "regimes_compteur",
        "analyse_enrichie",
        "maj",
    )
    if any(k in obj for k in cles_obs):
        if any(obj.get(k) not in (None, {}, [], "", 0) for k in cles_obs):
            return obj
    return {}


def extraire_observations_depuis_payload(payload):
    if not isinstance(payload, dict) or not payload:
        return {}

    chemins_prioritaires = (
        ("observations_sans_trade",),
        ("observations",),
        ("sans_trade",),
        ("shadow_observations",),
        ("apprentissage_sans_trade",),
        ("data", "observations_sans_trade"),
        ("data", "observations"),
        ("data",),
        ("etat", "observations_sans_trade"),
        ("etat", "observations"),
    )
    for chemin in chemins_prioritaires:
        cur = payload
        ok = True
        for step in chemin:
            if isinstance(cur, dict) and step in cur:
                cur = cur[step]
            else:
                ok = False
                break
        if ok and isinstance(cur, dict):
            extrait = _extraire_dict_obs_candidat(cur)
            if extrait:
                return extrait

    return _extraire_dict_obs_candidat(payload)


def _urls_obs_rapides_patch() -> list[str]:
    out = []
    for cle in (
        "URL_API_OBS_SANS_TRADE_VPS",
        "URL_API_OBSERVATIONS_VPS",
        "VPS_API_URL",
        "API_VPS_URL",
        "URL_API_VPS_BASE",
        "API_URL",
    ):
        val = _lire_secret_patch(cle, "").strip().rstrip("/")
        if val:
            if "/api/" in val or "/mlops/" in val:
                if val not in out:
                    out.append(val)
            else:
                for ep in ("/api/observations-sans-trade", "/api/observations", "/api/decisions", "/api/jeu"):
                    u = f"{val}{ep}"
                    if u not in out:
                        out.append(u)
    return out


def obtenir_urls_observations_candidates():
    urls = []
    for u in _urls_obs_rapides_patch():
        if u and u not in urls:
            urls.append(u)

    for _ep_obs in ("/api/observations-sans-trade", "/api/observations", "/api/decisions", "/api/jeu"):
        _u_cand = _resoudre_url_vps_publique(_ep_obs)
        if _u_cand and _u_cand not in urls:
            urls.append(_u_cand)

    base_custom = str(st.session_state.get("url_api_obs_override", "") or "").strip().rstrip("/")
    bases = [b for b in (base_custom, URL_API_VPS_BASE) if b]
    for b in bases:
        for path in ("/api/observations-sans-trade", "/api/observations", "/api/decisions", "/api/jeu"):
            full_u = f"{b}{path}"
            if full_u not in urls:
                urls.append(full_u)
    return urls


def charger_suivi_cycles_vente_dashboard():
    data = charger_json(FICHIER_SUIVI_CYCLES_VENTE, {})
    if not isinstance(data, dict) or not data:
        urls_cycles = [
            URL_API_SUIVI_VENTES_VPS,
            f"{URL_API_VPS_BASE}/api/suivi_cycles_vente",
            f"{URL_API_VPS_BASE}/api/suivi-cycles-vente-atteinte",
            URL_API_DECISIONS_VPS,
        ]
        for url_cand in urls_cycles:
            if not url_cand:
                continue
            try:
                resp = _req_get_memo(url_cand, 3)
                if resp.status_code == 200:
                    payload = resp.json()
                    if isinstance(payload, dict):
                        if isinstance(payload.get("suivi_cycles_vente"), dict) and payload["suivi_cycles_vente"]:
                            data = payload["suivi_cycles_vente"]
                            break
                        if isinstance(payload.get("suivi_cycles_vente_atteinte"), dict) and payload["suivi_cycles_vente_atteinte"]:
                            data = payload["suivi_cycles_vente_atteinte"]
                            break
                        if isinstance(payload.get("actifs"), dict) and payload["actifs"]:
                            data = payload["actifs"]
                            break
                        if any(k in payload for k in ("DOGE", "ETH", "ARGENT", "SOL", "MSTR", "BTC")):
                            data = payload
                            break
            except Exception:
                pass
    if isinstance(data, dict) and isinstance(data.get("actifs"), dict):
        return data["actifs"]
    return data if isinstance(data, dict) else {}


def extraire_resume_decisions_vente_et_agents(entry, agent_live=None):
    if not isinstance(entry, dict):
        entry = {}
    if not isinstance(agent_live, dict):
        agent_live = {}

    dpc = entry.get("decisions_post_cible")
    cible_atteinte = bool(entry.get("cible_atteinte", False))
    nb_cycles_cible = int(entry.get("nb_cycles_au_dessus_cible", 0) or 0)

    decision_vente = "AUCUNE VENTE (Hors position)" if str(entry.get("mode_entree", "")).startswith("OBSERVATION") else (
        "ATTENTE / CONSERVER" if not cible_atteinte else f"CIBLE ATTEINTE ({nb_cycles_cible}c)"
    )
    motif_vente = str(entry.get("motif_non_vente") or entry.get("motif_decision") or entry.get("raison") or "").strip()
    details_agents = []

    if isinstance(dpc, list) and dpc:
        dernier_dpc = dpc[-1] if isinstance(dpc[-1], dict) else {}
        decision_vente = str(
            dernier_dpc.get("decision_vente")
            or dernier_dpc.get("decision")
            or dernier_dpc.get("action")
            or decision_vente
        )
        if not motif_vente:
            motif_vente = str(dernier_dpc.get("motif") or dernier_dpc.get("raison") or "").strip()
        ag_dpc = dernier_dpc.get("decision_agents") or dernier_dpc.get("agents") or dernier_dpc.get("votes")
        if isinstance(ag_dpc, dict):
            for k_ag, v_ag in ag_dpc.items():
                if isinstance(v_ag, dict):
                    val_txt = v_ag.get("decision") or v_ag.get("action") or v_ag.get("signal") or v_ag.get("avis") or str(v_ag)
                    details_agents.append(f"{k_ag}: {val_txt}")
                else:
                    details_agents.append(f"{k_ag}: {v_ag}")
        elif isinstance(ag_dpc, list):
            for item_ag in ag_dpc:
                if isinstance(item_ag, dict):
                    nom_ag = item_ag.get("agent") or item_ag.get("nom") or "Agent"
                    val_ag = item_ag.get("decision") or item_ag.get("action") or item_ag.get("signal") or str(item_ag)
                    details_agents.append(f"{nom_ag}: {val_ag}")
                else:
                    details_agents.append(str(item_ag))
    elif isinstance(dpc, dict) and dpc:
        decision_vente = str(dpc.get("decision_vente") or dpc.get("decision") or dpc.get("action") or decision_vente)
        if not motif_vente:
            motif_vente = str(dpc.get("motif") or dpc.get("raison") or "").strip()
        ag_dpc = dpc.get("decision_agents") or dpc.get("agents")
        if isinstance(ag_dpc, dict):
            for k_ag, v_ag in ag_dpc.items():
                details_agents.append(f"{k_ag}: {v_ag}")

    if not details_agents and agent_live:
        action_ag = agent_live.get("action") or agent_live.get("decision_vente") or agent_live.get("decision")
        raison_ag = agent_live.get("raison") or agent_live.get("motif")
        if action_ag:
            details_agents.append(f"Agent actif: {action_ag}")
        if not motif_vente and raison_ag:
            motif_vente = str(raison_ag).strip()
        for cle_sous in ("votes", "agents", "decision_agents", "avis_agents"):
            sous_val = agent_live.get(cle_sous)
            if isinstance(sous_val, dict):
                for k_s, v_s in sous_val.items():
                    details_agents.append(f"{k_s}: {v_s}")

    if not motif_vente:
        if str(entry.get("mode_entree", "")).startswith("OBSERVATION"):
            motif_vente = f"Observation ({entry.get('mode_entree')})"
        elif cible_atteinte:
            motif_vente = "Cible atteinte — analyse sortie agents"
        else:
            motif_vente = "Cible non atteinte"

    resume_agents = " | ".join(details_agents) if details_agents else (
        f"Action: {agent_live.get('action')}" if agent_live.get("action") else "Aucun vote d'agent enregistré"
    )
    return {
        "decision_vente": decision_vente,
        "motif_vente": motif_vente,
        "resume_agents": resume_agents,
        "nb_decisions_post_cible": len(dpc) if isinstance(dpc, list) else (1 if isinstance(dpc, dict) and dpc else 0),
        "historique_post_cible": dpc if isinstance(dpc, (list, dict)) else [],
    }


def charger_observations_sans_trade_dashboard():
    obs_local = charger_json(FICHIER_OBSERVATIONS_SANS_TRADE, {})
    obs = _extraire_dict_obs_candidat(obs_local) if isinstance(obs_local, dict) else {}
    source_util = "fichier local" if obs else "aucune"
    diagnostics_urls = []

    if not obs:
        for url_cand in obtenir_urls_observations_candidates():
            try:
                resp = _req_get_memo(url_cand, 4.0)
                info_u = f"{url_cand} -> HTTP {resp.status_code}"
                if resp.status_code == 200:
                    try:
                        data_api = resp.json()
                    except Exception as exc_json:
                        diagnostics_urls.append(f"{info_u} (JSON invalide: {exc_json})")
                        continue
                    extrait = extraire_observations_depuis_payload(data_api if isinstance(data_api, dict) else {})
                    if extrait:
                        obs = extrait
                        source_util = url_cand
                        info_u += " (OK)"
                        diagnostics_urls.append(info_u)
                        break
                    info_u += " (200 sans données d'observation)"
                diagnostics_urls.append(info_u)
            except Exception as exc_req:
                diagnostics_urls.append(f"{url_cand} -> Erreur: {type(exc_req).__name__}: {exc_req}")

    if not obs:
        distant_logs = _recuperer_logs_distants_vps(URL_API_VPS_BASE, max_lignes=25)
        if isinstance(distant_logs, dict):
            extrait_d = extraire_observations_depuis_payload(distant_logs)
            if extrait_d:
                obs = extrait_d
                source_util = f"{URL_API_VPS_BASE}/api/logs"

    if not isinstance(obs, dict):
        obs = {}

    return {
        "maj": str(obs.get("maj", "") or ""),
        "regimes_compteur": obs.get("regimes_compteur", {}) if isinstance(obs.get("regimes_compteur"), dict) else {},
        "shadow_evalues": int(obs.get("shadow_evalues", 0) or 0),
        "faux_positifs_evites": int(obs.get("faux_positifs_evites", 0) or 0),
        "opportunites_manquees": int(obs.get("opportunites_manquees", 0) or 0),
        "opportunites_nettes_manquees": int(obs.get("opportunites_nettes_manquees", 0) or 0),
        "par_actif": obs.get("par_actif", {}) if isinstance(obs.get("par_actif"), dict) else {},
        "analyse_enrichie": obs.get("analyse_enrichie", {}) if isinstance(obs.get("analyse_enrichie"), dict) else {},
        "_source_url": source_util,
        "_diagnostics_urls": diagnostics_urls,
    }


def charger_note_robot_api_flask():
    for url_j in (URL_API_JEU_VPS, _resoudre_url_vps_publique("/api/jeu")):
        if not url_j:
            continue
        try:
            response = _req_get_memo(url_j, 3)
            if response.status_code == 200:
                data = response.json()
                if isinstance(data, dict) and data:
                    return data
        except Exception:
            pass
    return {}


def obtenir_etat_anti_crise_dashboard(decisions_vps=None):
    etat_local = charger_json(FICHIER_ETAT_ANTI_CRISE, {})
    etat_defaut = {
        "actif": False,
        "activated_at": 0.0,
        "activated_at_str": "",
        "raison": "",
        "signaux_normaux_24h": [],
        "signaux_replaces_24h": [],
        "signaux_anti_crise_24h": [],
    }
    if isinstance(etat_local, dict):
        etat_defaut.update(etat_local)
    if isinstance(decisions_vps, dict) and isinstance(decisions_vps.get("mode_anti_crise"), dict):
        etat_defaut.update(decisions_vps["mode_anti_crise"])

    now_ts = time.time()
    for cle_s in ("signaux_normaux_24h", "signaux_replaces_24h", "signaux_anti_crise_24h"):
        vals = etat_defaut.get(cle_s, [])
        if isinstance(vals, list):
            etat_defaut[cle_s] = [
                float(x.get("ts", x) if isinstance(x, dict) else x)
                for x in vals
                if (now_ts - float(x.get("ts", x) if isinstance(x, dict) else x)) <= 86400.0
            ]
        else:
            etat_defaut[cle_s] = []
    return etat_defaut


def extraire_date_transaction(tx):
    if not isinstance(tx, dict):
        return None
    for champ in ("Heure", "Date", "Timestamp", "timestamp", "date"):
        val = tx.get(champ)
        if not val:
            continue
        s = str(val).strip()
        for fmt in (
            "%d/%m/%Y %H:%M:%S",
            "%d/%m/%Y %H:%M",
            "%d/%m/%Y",
            "%Y-%m-%d %H:%M:%S",
            "%Y-%m-%dT%H:%M:%S",
            "%Y-%m-%d",
        ):
            try:
                return datetime.strptime(s[:len(datetime.now().strftime(fmt))], fmt)
            except Exception:
                pass
        try:
            return datetime.fromisoformat(s.replace("Z", "+00:00")).replace(tzinfo=None)
        except Exception:
            pass
    return None


def extraire_nombre(val):
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).replace("$", "").replace("€", "").replace(" ", "").replace(",", ".").strip()
    try:
        return float(s)
    except Exception:
        return None


def identifier_actif_transaction(tx):
    if not isinstance(tx, dict):
        return "INCONNU"
    texte_global = " ".join(
        str(tx.get(champ, ""))
        for champ in ("Actif", "Symbole", "Symbol", "Ticker", "Slot", "Details", "Raison")
        if tx.get(champ) is not None
    ).upper()
    if "DOGE" in texte_global:
        return "DOGE"
    if "MSTR" in texte_global:
        return "MSTR"
    if "ETH" in texte_global:
        return "ETH"
    if "SOL" in texte_global:
        return "SOL"
    if "BTC" in texte_global:
        return "BTC"
    for champ in ("Actif", "Symbole", "Symbol", "Ticker", "Slot"):
        val = tx.get(champ)
        if not val:
            continue
        s = str(val).strip().upper()
        for cfg in SLOTS_CONFIG_DEFAUT + SLOTS_CONFIG_ANTI_CRISE_DASH:
            if cfg["Actif"].upper() in s or cfg["TickerAlpaca"].upper().split("/")[0] in s:
                return cfg["Actif"]
        return s.replace("/USD", "").replace("USD", "").strip() or "INCONNU"
    return "INCONNU"


def normaliser_type_transaction(tx):
    if not isinstance(tx, dict):
        return ""
    raw = str(tx.get("Type", tx.get("Action", tx.get("Side", "")))).upper().strip()
    if raw in ("ACHAT", "BUY", "ACHETER"):
        return "ACHAT"
    if raw in ("VENTE", "SELL", "VENDRE"):
        return "VENTE"
    return raw


def extraire_mode_entree_transaction(tx, actif=None, montant=None):
    if not isinstance(tx, dict):
        return "STANDARD"
    mode_brut = str(tx.get("ModeEntree", tx.get("Tranche", tx.get("TypeAchat", tx.get("ModeAchat", tx.get("Mode", "")))))).upper().strip()
    details_brut = str(tx.get("Details", tx.get("Raison", tx.get("Slot", "")))).upper()
    if (
        mode_brut == "ACHAT_RAPIDE"
        or "ACHAT_RAPIDE" in mode_brut
        or "ACHAT RAPIDE" in mode_brut
        or "ACHAT_RAPIDE" in details_brut
        or "ACHAT RAPIDE" in details_brut
        or "IMPULSION RAPIDE" in details_brut
        or "VENTE RAPIDE" in details_brut
    ):
        return "ACHAT_RAPIDE"
    if mode_brut == "STANDARD" or "STANDARD" in mode_brut:
        return "STANDARD"
    actif_u = str(actif or identifier_actif_transaction(tx)).upper()
    montant_val = abs(float(montant)) if montant is not None else abs(float(extraire_nombre(tx.get("Montant")) or 0.0))
    if actif_u == "ETH" and montant_val >= 850.0:
        return "ACHAT_RAPIDE"
    return "STANDARD"


def calculer_frais_operation(
    actif,
    montant_achat,
    montant_vente,
    est_cloture,
    frais_explicites=None,
    type_ordre_achat=None,
    type_ordre_vente=None,
):
    if frais_explicites is not None and frais_explicites > 0:
        return round(float(frais_explicites), 4)
    actifs_crypto = {"ETH", "SOL", "BTC", "DOGE"}
    actif_u = str(actif or "").upper()
    ord_a = str(type_ordre_achat or "").upper()
    ord_v = str(type_ordre_vente or "").upper()
    if actif_u in actifs_crypto:
        if actif_u == "ETH" and abs(float(montant_achat or 0.0) - 1300.0) <= 1.0 and (not est_cloture or abs(float(montant_vente or 0.0) - 1300.0) <= 15.0):
            return 6.49 if est_cloture else 3.245
        taux_a = 0.0015 if ord_a == "LIMIT" else 0.0025
        taux_v = 0.0015 if ord_v == "LIMIT" else 0.0025
        frais_a = abs(montant_achat) * taux_a if montant_achat > 0 else 0.0
        frais_v = abs(montant_vente) * taux_v if (est_cloture and montant_vente > 0) else 0.0
        return round(frais_a + frais_v, 4)
    return 0.01 if (est_cloture and montant_vente > 0) else 0.0


def charger_decisions_agents_depuis_vps():
    for url_d in (URL_API_DECISIONS_VPS, _resoudre_url_vps_publique("/api/decisions")):
        if not url_d:
            continue
        try:
            response = _req_get_memo(url_d, 3)
            if response.status_code == 200:
                data = response.json()
                if isinstance(data, dict) and data:
                    return data
        except Exception:
            pass
    return {}


def nettoyer_decisions_sans_doublons(decisions_brutes):
    if not isinstance(decisions_brutes, dict):
        return {}

    actifs_juge = {}
    if isinstance(decisions_brutes.get("agent_juge"), dict) and isinstance(decisions_brutes["agent_juge"].get("actifs"), dict):
        actifs_juge = decisions_brutes["agent_juge"]["actifs"]

    cles_ignorees = {"agent_juge"}
    resultat_propre = {}

    for cle, val in decisions_brutes.items():
        if cle in cles_ignorees:
            continue
        if isinstance(val, dict):
            actif_fusionne = dict(val)
            mode_entree_val = str(actif_fusionne.get("mode_entree", "STANDARD")).upper()
            actif_fusionne["type_achat"] = "ACHAT RAPIDE" if mode_entree_val == "ACHAT_RAPIDE" else "STANDARD"
            if cle in actifs_juge and isinstance(actifs_juge[cle], dict):
                for k_juge, v_juge in actifs_juge[cle].items():
                    if k_juge not in actif_fusionne:
                        actif_fusionne[k_juge] = v_juge
            resultat_propre[cle] = actif_fusionne
        else:
            resultat_propre[cle] = val

    if isinstance(decisions_brutes.get("agent_juge"), dict):
        for k_meta, v_meta in decisions_brutes["agent_juge"].items():
            if k_meta != "actifs" and k_meta not in resultat_propre:
                resultat_propre[k_meta] = v_meta

    return resultat_propre


def determiner_type_ordre_recommande_robot(actif, mode_achat, agent_info=None, worker_info=None):
    if isinstance(worker_info, dict) and str(worker_info.get("TypeOrdre", "")).upper() in ("LIMIT", "MARKET"):
        return str(worker_info.get("TypeOrdre")).upper()
    if isinstance(agent_info, dict):
        for cle in ("type_ordre_execution", "type_ordre", "execution_type"):
            val = str(agent_info.get(cle, "")).upper().strip()
            if val in ("LIMIT", "MARKET"):
                return val
    actif_u = str(actif or "").upper()
    mode_u = str(mode_achat or "STANDARD").upper()
    if mode_u == "ACHAT_RAPIDE" and actif_u in ("ETH", "SOL", "DOGE"):
        return "LIMIT (Impulsion)"
    if actif_u in ("ETH", "SOL", "DOGE"):
        return "LIMIT / MARKET (Auto)"
    return "MARKET"


def determiner_mode_achat_actif(actif, worker_info, transactions_list, agents_dict):
    if isinstance(transactions_list, list):
        meilleur_dt = None
        meilleur_mode = None
        for t in transactions_list:
            if isinstance(t, dict) and normaliser_type_transaction(t) == "ACHAT" and actif.upper() in str(t.get("Slot", t.get("Actif", ""))).upper():
                montant_t = extraire_nombre(t.get("Montant"))
                mode_tx = extraire_mode_entree_transaction(t, actif=actif, montant=montant_t)
                dt_tx = extraire_date_transaction(t)
                if meilleur_mode is None:
                    meilleur_mode = mode_tx
                    meilleur_dt = dt_tx
                elif dt_tx is not None and (meilleur_dt is None or dt_tx >= meilleur_dt):
                    meilleur_mode = mode_tx
                    meilleur_dt = dt_tx
        if meilleur_mode is not None:
            return meilleur_mode
    if isinstance(worker_info, dict) and str(worker_info.get("ModeEntree", "")).upper() == "ACHAT_RAPIDE":
        return "ACHAT_RAPIDE"
    if isinstance(worker_info, dict) and str(worker_info.get("ModeEntree", "")).upper() == "STANDARD":
        return "STANDARD"
    if isinstance(agents_dict, dict):
        info_ag = agents_dict.get(actif)
        if isinstance(info_ag, dict):
            if str(info_ag.get("mode_entree", "")).upper() == "ACHAT_RAPIDE":
                return "ACHAT_RAPIDE"
            if "Impulsion" in str(info_ag.get("raison", "")) or "Rapide" in str(info_ag.get("raison", "")):
                return "ACHAT_RAPIDE"
    return "STANDARD"


if "positions_verrouillees" not in st.session_state:
    st.session_state["positions_verrouillees"] = {}


def calculer_atr(actif):
    volatilites = {
        "ETH": 12.50, "SOL": 1.45, "BTC": 350.00, "DOGE": 0.015,
        "Argent": 0.35, "Platine": 8.50, "Palladium": 7.20,
        "USD": 0.40, "GBP": 0.30, "CHF": 0.25, "MSTR": 18.00, "Or": 15.00,
    }
    return volatilites.get(actif, 1.0)


def verrouiller_mode_et_cible_position(slot_nom, actif_slot, prix_achat, quantite, worker_info, transactions_list, agents_dict):
    verrous = st.session_state.setdefault("positions_verrouillees", {})
    cle_pos = f"{slot_nom}_{actif_slot}_{round(float(prix_achat), 6)}_{round(float(quantite), 8)}"
    if cle_pos in verrous:
        entree_figee = verrous[cle_pos]
        return entree_figee["mode_achat"], entree_figee["prix_cible"]

    mode_achat = determiner_mode_achat_actif(actif_slot, worker_info, transactions_list, agents_dict)
    montant_pos = float(prix_achat) * float(quantite)
    if mode_achat != "ACHAT_RAPIDE" and str(actif_slot).upper() == "ETH" and montant_pos >= 850.0:
        mode_achat = "ACHAT_RAPIDE"
    achat_rapide = (mode_achat == "ACHAT_RAPIDE")

    if prix_achat > 0 and quantite > 0:
        if achat_rapide and actif_slot in ["ETH", "SOL"]:
            if actif_slot == "ETH":
                frais_est = 6.49 if abs(montant_pos - 1300.0) <= 1.0 else (montant_pos * 0.0025 * 2.0)
                hausse_brute_usd = max(8.49, round(frais_est + 2.00, 2))
                prix_cible = round(prix_achat + (hausse_brute_usd / float(quantite)), 4)
            else:
                prix_cible = round(prix_achat * 1.005, 4)
        elif achat_rapide and actif_slot == "DOGE":
            prix_cible = round(prix_achat * 1.0065, 6)
        elif achat_rapide and actif_slot == "MSTR":
            prix_cible = round(prix_achat * 1.0055, 4)
        else:
            atr_actuel = calculer_atr(actif_slot)
            marge_securite_frais = prix_achat * 0.04
            prix_cible = round(prix_achat + max(marge_securite_frais, atr_actuel * 1.5), 4)
    else:
        prix_cible = 0.0

    prefixe_slot = f"{slot_nom}_{actif_slot}_"
    for k_ex in [k for k in verrous if k.startswith(prefixe_slot) and k != cle_pos]:
        del verrous[k_ex]

    verrous[cle_pos] = {"mode_achat": mode_achat, "prix_cible": prix_cible}
    return mode_achat, prix_cible


@st.cache_data(ttl=60)
def obtenir_taux_alpaca():
    try:
        if crypto_data_client is None:
            return 0.92
        req = CryptoBarsRequest(symbol_or_symbols="EUR/USD", timeframe=TimeFrame.Minute, start=datetime.now() - timedelta(hours=1))
        bars = crypto_data_client.get_crypto_bars(req)
        if "EUR/USD" in bars and len(bars["EUR/USD"]) > 0:
            df = bars["EUR/USD"].df
            val = float(df.iloc[-1]["close"])
            if val > 0:
                return round(1.0 / val, 4)
    except Exception:
        pass
    return 0.92


@st.cache_data(ttl=10)
def obtenir_tous_les_prix_live():
    prix_dict = {
        "ETH/USD": 2230.0, "SOL/USD": 195.0, "BTC/USD": 68000.0, "DOGE/USD": 0.30,
        "SPY": 580.0, "FXB": 130.0, "FXF": 110.0, "MSTR": 300.0,
        "GLD": 250.0, "SLV": 30.0, "PPLT": 95.0, "PALL": 1050.0, "USO": 75.0,
    }
    crypto_symbols = ["ETH/USD", "SOL/USD", "BTC/USD", "DOGE/USD"]
    stock_symbols = ["SPY", "FXB", "FXF", "MSTR", "GLD", "SLV", "PPLT", "PALL", "USO"]
    try:
        if crypto_data_client is not None:
            trade_req_c = CryptoLatestTradeRequest(symbol_or_symbols=crypto_symbols)
            res_c = crypto_data_client.get_crypto_latest_trade(trade_req_c)
            for sym in crypto_symbols:
                if sym in res_c:
                    prix_dict[sym] = float(res_c[sym].price)
    except Exception:
        pass
    try:
        if stock_data_client is not None:
            trade_req_s = StockLatestTradeRequest(symbol_or_symbols=stock_symbols)
            res_s = stock_data_client.get_stock_latest_trade(trade_req_s)
            for sym in stock_symbols:
                if sym in res_s:
                    prix_dict[sym] = float(res_s[sym].price)
    except Exception:
        pass
    return prix_dict


def est_hors_heures_wall_street():
    tz_ny = timezone("America/New_York")
    maintenant_ny = datetime.now(tz_ny)
    if maintenant_ny.weekday() >= 5:
        return True
    t_actuel = maintenant_ny.hour * 60 + maintenant_ny.minute
    t_ouv = 9 * 60 + 30
    t_ferm = 16 * 60
    return t_actuel >= (t_ferm + 5) or t_actuel <= (t_ouv - 60)


def recuperer_compte_alpaca_reel():
    try:
        client = get_trading_client()
        if not client:
            return 0.0, 0.0, 0.0, {}
        account = client.get_account()
        positions = client.get_all_positions()
        cash_libre = float(account.cash)
        valeur_totale = float(account.equity) if hasattr(account, "equity") else cash_libre
        total_investi_reel = 0.0
        positions_dict = {}
        for p in positions:
            market_val = float(p.market_value)
            total_investi_reel += market_val
            sym = p.symbol.upper()
            pos_info = {
                "qty": float(p.qty),
                "market_value": market_val,
                "current_price": float(p.current_price) if hasattr(p, "current_price") else 0.0,
                "avg_entry_price": float(p.avg_entry_price) if hasattr(p, "avg_entry_price") else 0.0,
                "unrealized_pl": float(p.unrealized_pl) if hasattr(p, "unrealized_pl") else 0.0,
            }
            positions_dict[sym] = pos_info
            positions_dict[sym.replace("/", "").replace("-", "")] = pos_info
        if valeur_totale <= 0:
            valeur_totale = cash_libre + total_investi_reel
        return cash_libre, valeur_totale, total_investi_reel, positions_dict
    except Exception as e:
        print(f"[ERREUR API ALPACA DASHBOARD] {e}")
        return 0.0, 0.0, 0.0, {}


def _formater_champ_lisible(valeur):
    if isinstance(valeur, bool):
        return "Oui" if valeur else "Non"
    if isinstance(valeur, (int, float)):
        return f"{valeur}"
    if isinstance(valeur, dict):
        if not valeur:
            return "—"
        return ", ".join(f"{k}: {_formater_champ_lisible(v)}" for k, v in valeur.items())
    if isinstance(valeur, list):
        if not valeur:
            return "—"
        return " | ".join(_formater_champ_lisible(v) for v in valeur)
    return str(valeur) if valeur not in (None, "") else "—"


def rendre_onglet_analyse_et_simulation(obs_source, agents_source, mode_ac_source):
    st.subheader("🧪 Analyse et Simulation — Décisions & Analyses des Agents")
    st.caption("Vue synthétique et lisible des évaluations d'agents, des cycles de vente et de l'apprentissage sans trade.")

    obs_f = obs_source if isinstance(obs_source, dict) else charger_observations_sans_trade_dashboard()
    par_actif_obs = obs_f.get("par_actif", {}) if isinstance(obs_f.get("par_actif"), dict) else {}
    analyse_enrichie_obs = obs_f.get("analyse_enrichie", {}) if isinstance(obs_f.get("analyse_enrichie"), dict) else {}
    agents_dec_f = agents_source if isinstance(agents_source, dict) else charger_decisions_agents_depuis_vps()
    decisions_propres = nettoyer_decisions_sans_doublons(agents_dec_f) if isinstance(agents_dec_f, dict) else {}
    suivi_ventes_f = charger_suivi_cycles_vente_dashboard()
    mode_ac_f = bool(mode_ac_source)

    # --- 1. RÉSULTATS & ANALYSES DES AGENTS PAR ACTIF (AFFICHAGE SOIGNÉ) ---
    st.markdown("### 🤖 Résultats, Analyses & Décisions des Agents")
    fiches_agents = []
    for cle_ag, val_ag in decisions_propres.items():
        if isinstance(val_ag, dict):
            action_ag = val_ag.get("action") or val_ag.get("decision") or "ATTENTE"
            mode_ag = val_ag.get("mode_entree") or val_ag.get("type_achat") or "STANDARD"
            raison_ag = val_ag.get("raison") or val_ag.get("motif") or val_ag.get("analyse") or "Analyse en cours"
            conf_ag = val_ag.get("confiance") or val_ag.get("score")
            ordre_ag = determiner_type_ordre_recommande_robot(cle_ag, mode_ag, val_ag)

            sous_votes = {}
            for k_v in ("votes", "agents", "decision_agents", "avis_agents", "signaux"):
                if isinstance(val_ag.get(k_v), dict) and val_ag[k_v]:
                    sous_votes.update(val_ag[k_v])

            fiches_agents.append({
                "actif": cle_ag,
                "action": str(action_ag),
                "mode": str(mode_ag),
                "ordre": ordre_ag,
                "confiance": f"{conf_ag}" if conf_ag is not None else "—",
                "raison": str(raison_ag),
                "votes_texte": _formater_champ_lisible(sous_votes) if sous_votes else "Consensus agent principal",
            })

    if fiches_agents:
        for idx_f in range(0, len(fiches_agents), 2):
            cols_f = st.columns(2)
            for col_idx, fiche in enumerate(fiches_agents[idx_f:idx_f + 2]):
                with cols_f[col_idx]:
                    badge_ac = '<span class="agent-badge">ANTI-CRISE</span>' if (mode_ac_f and fiche["actif"] in ("MSTR", "DOGE")) else ""
                    st.markdown(
                        f"""
                        <div class="agent-card">
                            <div style="font-size:1.05rem;font-weight:700;margin-bottom:6px;">
                                🎯 {fiche['actif']} {badge_ac}
                            </div>
                            <div style="margin-bottom:6px;">
                                <b>Décision :</b> <code>{fiche['action']}</code> &nbsp;|&nbsp;
                                <b>Mode :</b> <code>{fiche['mode']}</code> &nbsp;|&nbsp;
                                <b>Ordre :</b> <code>{fiche['ordre']}</code>
                            </div>
                            <div style="margin-bottom:8px;"><b>Analyse / Motif :</b> {fiche['raison']}</div>
                            <div style="font-size:0.9rem;opacity:0.9;"><b>Détails / Signaux agents :</b> {fiche['votes_texte']}</div>
                        </div>
                        """,
                        unsafe_allow_html=True,
                    )
    else:
        st.info("Aucune décision d'agent active remontée pour le moment.")

    # --- 2. DÉCISIONS DE VENTE & CYCLES POST-CIBLE ---
    st.markdown("---")
    st.markdown("### 🎯 Suivi des Cibles & Décisions de Sortie par Actif")
    if isinstance(suivi_ventes_f, dict) and suivi_ventes_f:
        nb_actifs_suivis = len(suivi_ventes_f)
        nb_cibles_atteintes = sum(1 for v in suivi_ventes_f.values() if isinstance(v, dict) and v.get("cible_atteinte"))
        total_cycles_cible = sum(int(v.get("nb_cycles_au_dessus_cible", 0) or 0) for v in suivi_ventes_f.values() if isinstance(v, dict))
        nb_decisions_dpc = sum(
            len(v.get("decisions_post_cible")) if isinstance(v.get("decisions_post_cible"), list)
            else (1 if isinstance(v.get("decisions_post_cible"), dict) and v.get("decisions_post_cible") else 0)
            for v in suivi_ventes_f.values() if isinstance(v, dict)
        )

        dv1, dv2, dv3, dv4 = st.columns(4)
        dv1.metric("Actifs Suivis", f"{nb_actifs_suivis}")
        dv2.metric("Cibles Atteintes", f"{nb_cibles_atteintes}")
        dv3.metric("Cycles au-dessus Cible", f"{total_cycles_cible}")
        dv4.metric("Évaluations Post-Cible", f"{nb_decisions_dpc}")

        lignes_ventes_agents = []
        for actif_k, val_k in suivi_ventes_f.items():
            if not isinstance(val_k, dict):
                continue
            ag_k = decisions_propres.get(actif_k, {}) if isinstance(decisions_propres, dict) else {}
            infos_dec = extraire_resume_decisions_vente_et_agents(val_k, ag_k if isinstance(ag_k, dict) else {})
            px_ent_k = float(val_k.get("prix_entree", 0.0) or 0.0)
            cible_k = float(val_k.get("cible_brute_reference_usd", 0.0) or 0.0)
            pnl_brut_max_k = float(val_k.get("pnl_brut_max_usd", 0.0) or 0.0)
            pnl_net_max_k = float(val_k.get("pnl_net_max_usd", 0.0) or 0.0)
            lignes_ventes_agents.append({
                "Actif": actif_k,
                "Mode": str(val_k.get("mode_entree", "N/A")),
                "Prix Entrée": f"{px_ent_k:.4f} $" if px_ent_k > 0 else "—",
                "Cible Brute": f"{cible_k:.2f} $",
                "PnL Brut Max": f"{pnl_brut_max_k:+.2f} $",
                "PnL Net Max": f"{pnl_net_max_k:+.2f} $",
                "Cible": "✅ Atteinte" if val_k.get("cible_atteinte") else "⏳ En attente",
                "Cycles": int(val_k.get("nb_cycles_au_dessus_cible", 0) or 0),
                "Décision Vente": infos_dec["decision_vente"],
                "Analyse Agents": infos_dec["resume_agents"],
                "Motif": infos_dec["motif_vente"],
                "MAJ": formater_date_maj_courte(val_k.get("derniere_maj_iso", "")),
            })

        if lignes_ventes_agents:
            st.dataframe(pd.DataFrame(lignes_ventes_agents), use_container_width=True, hide_index=True)

        actifs_vente_liste = [k for k, v in suivi_ventes_f.items() if isinstance(v, dict)]
        if actifs_vente_liste:
            actif_vente_sel = st.selectbox(
                "Sélectionner un actif pour consulter le détail de l'analyse agent :",
                options=actifs_vente_liste,
                key="sel_actif_decision_vente_agents_demo",
            )
            entry_sel = suivi_ventes_f.get(actif_vente_sel, {})
            ag_sel = decisions_propres.get(actif_vente_sel, {}) if isinstance(decisions_propres, dict) else {}
            infos_sel = extraire_resume_decisions_vente_et_agents(entry_sel, ag_sel if isinstance(ag_sel, dict) else {})

            st.markdown(
                f"""
                <div class="agent-card">
                    <div style="font-weight:700;font-size:1rem;margin-bottom:6px;">📌 Synthèse détaillée — {actif_vente_sel}</div>
                    <div><b>Décision de sortie / vente :</b> {infos_sel['decision_vente']}</div>
                    <div><b>Motif / Justification :</b> {infos_sel['motif_vente']}</div>
                    <div><b>Analyses & votes des agents :</b> {infos_sel['resume_agents']}</div>
                </div>
                """,
                unsafe_allow_html=True,
            )

            hist_dpc = infos_sel["historique_post_cible"]
            if isinstance(hist_dpc, list) and hist_dpc:
                rows_dpc = []
                for item_h in hist_dpc:
                    if isinstance(item_h, dict):
                        rows_dpc.append({
                            "Horodatage": formater_date_maj_courte(item_h.get("timestamp") or item_h.get("date") or item_h.get("maj") or ""),
                            "Décision": str(item_h.get("decision_vente") or item_h.get("decision") or item_h.get("action") or "—"),
                            "Motif": str(item_h.get("motif") or item_h.get("raison") or "—"),
                            "Agents": _formater_champ_lisible(item_h.get("decision_agents") or item_h.get("agents") or item_h.get("votes") or {}),
                        })
                if rows_dpc:
                    st.caption("Historique structuré des évaluations post-cible")
                    st.dataframe(pd.DataFrame(rows_dpc), use_container_width=True, hide_index=True)

            if isinstance(ag_sel, dict) and ag_sel:
                rows_ag_det = [
                    {"Critère / Indicateur": str(k_a), "Valeur / Analyse": _formater_champ_lisible(v_a)}
                    for k_a, v_a in ag_sel.items()
                ]
                st.caption("Paramètres et signaux courants de l'agent sur l'actif")
                st.dataframe(pd.DataFrame(rows_ag_det), use_container_width=True, hide_index=True)
    else:
        st.info("Aucune donnée de cycle de vente disponible pour le moment.")

    # --- 3. RÉGIMES DE MARCHÉ & APPRENTISSAGE SANS TRADE ---
    st.markdown("---")
    st.markdown("### 🧠 Régimes de Marché & Apprentissage Sans Trade")
    reg_comp_f = obs_f.get("regimes_compteur", {}) if isinstance(obs_f.get("regimes_compteur"), dict) else {}
    maj_brute = str(obs_f.get("maj") or "").strip()
    maj_courte = formater_date_maj_courte(maj_brute)

    r1, r2, r3, r4 = st.columns(4)
    r1.metric("Shadow Évalués (5 min)", f"{obs_f.get('shadow_evalues', 0)}")
    r2.metric("Faux Positifs Évités", f"{obs_f.get('faux_positifs_evites', 0)}")
    r3.metric("Opportunités Manquées", f"{obs_f.get('opportunites_manquees', 0)}")
    r4.metric("MAJ Obs.", maj_courte)

    if reg_comp_f:
        df_reg_glob = pd.DataFrame(
            [{"Régime de Marché": k, "Occurrences": int(v)} for k, v in sorted(reg_comp_f.items(), key=lambda item: item[1], reverse=True)]
        )
        st.dataframe(df_reg_glob, use_container_width=True, hide_index=True)

    if par_actif_obs:
        lignes_obs_act = []
        for act_k, val_k in sorted(par_actif_obs.items()):
            if not isinstance(val_k, dict):
                continue
            regs_k = val_k.get("regimes", {}) if isinstance(val_k.get("regimes"), dict) else {}
            reg_dom_k = max(regs_k.items(), key=lambda item: item[1])[0] if regs_k else "N/A"
            detail_regs_k = ", ".join(f"{rk}: {rv}" for rk, rv in sorted(regs_k.items(), key=lambda item: item[1], reverse=True)) if regs_k else "—"
            det_act_k = analyse_enrichie_obs.get(act_k, {}) if isinstance(analyse_enrichie_obs.get(act_k), dict) else {}
            lignes_obs_act.append({
                "Actif": act_k,
                "Régime Dominant": reg_dom_k,
                "Observations": int(val_k.get("observations", 0) or 0),
                "Faux Positifs Évités": int(val_k.get("faux_positifs_evites", 0) or 0),
                "Opportunités Manquées": int(val_k.get("opportunites_manquees", 0) or 0),
                "Opp. Nettes": int(det_act_k.get("opportunites_nettes_manquees", 0) or 0),
                "Gain Net Moy. %": f"{float(det_act_k.get('gain_net_moyen_pct', 0.0) or 0.0):+.4f}%",
                "MFE Moy. %": f"{float(det_act_k.get('mfe_moyen_pct', 0.0) or 0.0):+.4f}%",
                "MAE Moy. %": f"{float(det_act_k.get('mae_moyen_pct', 0.0) or 0.0):+.4f}%",
                "Détail Régimes": detail_regs_k,
            })
        if lignes_obs_act:
            st.dataframe(pd.DataFrame(lignes_obs_act), use_container_width=True, hide_index=True)

    actifs_enrichis_dispo = [k for k in sorted(analyse_enrichie_obs.keys()) if isinstance(analyse_enrichie_obs.get(k), dict)]
    if actifs_enrichis_dispo:
        st.markdown("#### 🔬 Analyse Enrichie Sans Trade (Net Frais, MFE/MAE & Séances)")
        actif_enrichi_sel = st.selectbox("Actif (analyse enrichie)", options=actifs_enrichis_dispo, key="sel_actif_enrichi_demo")
        d_act_enr = analyse_enrichie_obs.get(actif_enrichi_sel, {})
        n1, n2, n3, n4 = st.columns(4)
        n1.metric("Opp. Nettes Manquées", int(obs_f.get("opportunites_nettes_manquees", 0) or 0))
        n2.metric(f"Gain Net Moy. ({actif_enrichi_sel})", f"{float(d_act_enr.get('gain_net_moyen_pct', 0.0) or 0.0):+.4f}%")
        n3.metric(f"MFE Moy. ({actif_enrichi_sel})", f"{float(d_act_enr.get('mfe_moyen_pct', 0.0) or 0.0):+.4f}%")
        n4.metric(f"MAE Moy. ({actif_enrichi_sel})", f"{float(d_act_enr.get('mae_moyen_pct', 0.0) or 0.0):+.4f}%")

        col_enr_g, col_enr_d = st.columns(2)
        with col_enr_g:
            st.caption("Par régime de marché")
            par_reg_enr = d_act_enr.get("par_regime", {}) if isinstance(d_act_enr.get("par_regime"), dict) else {}
            if par_reg_enr:
                rows_reg_enr = [
                    {
                        "Régime": rk,
                        "Obs.": int(rv.get("count", 0) or 0),
                        "Opp. Nettes": int(rv.get("opportunites_nettes_manquees", 0) or 0),
                        "Gain Net Moy. %": f"{float(rv.get('gain_net_moyen_pct', 0.0) or 0.0):+.4f}%",
                        "MFE Moy. %": f"{float(rv.get('mfe_moyen_pct', 0.0) or 0.0):+.4f}%",
                        "MAE Moy. %": f"{float(rv.get('mae_moyen_pct', 0.0) or 0.0):+.4f}%",
                    }
                    for rk, rv in par_reg_enr.items() if isinstance(rv, dict)
                ]
                st.dataframe(rows_reg_enr, use_container_width=True, hide_index=True)
        with col_enr_d:
            st.caption("Par séance & alignement multi-horizons")
            par_sea_enr = d_act_enr.get("par_seance", {}) if isinstance(d_act_enr.get("par_seance"), dict) else {}
            if par_sea_enr:
                rows_sea_enr = [
                    {
                        "Séance": sk,
                        "Obs.": int(sv.get("count", 0) or 0),
                        "Opp. Nettes": int(sv.get("opportunites_nettes_manquees", 0) or 0),
                        "Gain Net Moy. %": f"{float(sv.get('gain_net_moyen_pct', 0.0) or 0.0):+.4f}%",
                    }
                    for sk, sv in par_sea_enr.items() if isinstance(sv, dict)
                ]
                st.dataframe(rows_sea_enr, use_container_width=True, hide_index=True)

            par_ali_enr = d_act_enr.get("par_alignement", {}) if isinstance(d_act_enr.get("par_alignement"), dict) else {}
            if par_ali_enr:
                rows_ali_enr = [
                    {
                        "Alignement": ak,
                        "Obs.": int(av.get("count", 0) or 0),
                        "Opp. Nettes": int(av.get("opportunites_nettes_manquees", 0) or 0),
                        "Gain Net Moy. %": f"{float(av.get('gain_net_moyen_pct', 0.0) or 0.0):+.4f}%",
                    }
                    for ak, av in par_ali_enr.items() if isinstance(av, dict)
                ]
                st.dataframe(rows_ali_enr, use_container_width=True, hide_index=True)

    # --- 4. DIAGNOSTICS MLOPS & RISQUE QUANTITATIF (AFFICHAGE LISIBLE) ---
    st.markdown("---")
    st.markdown("### 🔍 Surveillance MLOps & Gestion du Risque")
    api_url_diag = _lire_secret_patch("API_URL", "https://robot-trading-ala5.onrender.com").rstrip("/")

    col_d1, col_d2 = st.columns(2)
    with col_d1:
        if st.button("🚀 Vérifier l'État de Santé Système", key="btn_diag_mlops_demo", use_container_width=True):
            with st.spinner("Vérification des composants..."):
                try:
                    rep = _req_get_memo(f"{api_url_diag}/mlops/sante-complete", 5)
                    if rep.status_code == 200:
                        data = rep.json()
                        statut = data.get("statut_global", "INCONNU")
                        if statut == "OPERATIONNEL":
                            st.success(f"Statut Global : {statut} ✅")
                        else:
                            st.warning(f"Statut Global : {statut} ⚠️")
                        rows_sante = [
                            {"Composant": str(k), "État / Détail": _formater_champ_lisible(v)}
                            for k, v in data.items() if k != "statut_global"
                        ]
                        if rows_sante:
                            st.dataframe(pd.DataFrame(rows_sante), use_container_width=True, hide_index=True)
                    else:
                        st.info("Endpoint de santé indisponible sur l'API distante.")
                except Exception as exc_ml:
                    st.warning(f"Diagnostic système non accessible : {exc_ml}")

    with col_d2:
        if st.button("🛡️ Vérifier les Filtres de Risque", key="btn_diag_risque_demo", use_container_width=True):
            with st.spinner("Vérification des paramètres de risque..."):
                try:
                    rep_r = _req_get_memo(f"{api_url_diag}/mlops/risque", 5)
                    if rep_r.status_code == 200:
                        data_r = rep_r.json()
                        statut_r = data_r.get("statut_risque", "INCONNU")
                        if statut_r == "SECURISE":
                            st.success(f"Statut du Risque : {statut_r} ✅")
                        else:
                            st.warning(f"Statut du Risque : {statut_r} ⚠️")
                        rows_risque = [
                            {"Filtre / Règle": str(k), "État / Valeur": _formater_champ_lisible(v)}
                            for k, v in data_r.items() if k != "statut_risque"
                        ]
                        if rows_risque:
                            st.dataframe(pd.DataFrame(rows_risque), use_container_width=True, hide_index=True)
                    else:
                        st.info("Endpoint de risque indisponible sur l'API distante.")
                except Exception as exc_rk:
                    st.warning(f"Analyse de risque non accessible : {exc_rk}")


# ==========================================
# --- BLOC 4 : Interface & Affichage ---
# ==========================================
try:
    taux_actuel = obtenir_taux_alpaca()
    donnees_alpaca_reelles = recuperer_compte_alpaca_reel()
    slots_config = [dict(s) for s in SLOTS_CONFIG_DEFAUT] + [dict(s) for s in SLOTS_CONFIG_ANTI_CRISE_DASH]
    slots_sync = charger_json(FICHIER_ETAT_SLOTS, [])
    agents_decisions = charger_decisions_agents_depuis_vps()
    donnees_jeu_flask = charger_note_robot_api_flask()
    etat_jeu_flask = donnees_jeu_flask.get("etat", {}) if isinstance(donnees_jeu_flask, dict) else {}
    note_robot_flask = float(etat_jeu_flask.get("note", 0.0) or 0.0) if isinstance(etat_jeu_flask, dict) else 0.0
    serie_20_jours_flask = int(etat_jeu_flask.get("jours_consecutifs_20", 0) or 0) if isinstance(etat_jeu_flask, dict) else 0
    requis_20_jours_flask = int(etat_jeu_flask.get("jours_requis_maintien", 15) or 15) if isinstance(etat_jeu_flask, dict) else 15
    etat_anti_crise = obtenir_etat_anti_crise_dashboard(agents_decisions)
    mode_anti_crise_actif = bool(etat_anti_crise.get("actif", False))
    obs_sans_trade = charger_observations_sans_trade_dashboard()
    prix_cache = obtenir_tous_les_prix_live()

    if donnees_alpaca_reelles:
        total_cash, valeur_totale_portefeuille, total_investi, positions_alpaca = donnees_alpaca_reelles
    else:
        total_cash, valeur_totale_portefeuille, total_investi, positions_alpaca = 0.0, 0.0, 0.0, {}

    transactions_jour = charger_json(FICHIER_TRANSACTIONS, [])
    transactions_memoire = charger_json(FICHIER_TRANSACTIONS_MEMOIRE, [])
    transactions_toutes = (
        (transactions_jour if isinstance(transactions_jour, list) else [])
        + (transactions_memoire if isinstance(transactions_memoire, list) else [])
    )
    systeme_etat = charger_json(FICHIER_SYSTEME_ETAT, {"kill_switch": False})

    tz_ny = timezone("America/New_York")
    tz_bali = timezone("Asia/Jakarta")

    h_sys = datetime.now().strftime("%H:%M:%S")
    h_ny = datetime.now(tz_ny).strftime("%H:%M:%S")
    h_bali = datetime.now(tz_bali).strftime("%H:%M:%S")
except Exception as _err_bloc4:
    taux_actuel = 0.92
    slots_config = []
    slots_sync = []
    agents_decisions = {}
    note_robot_flask = 0.0
    serie_20_jours_flask = 0
    requis_20_jours_flask = 15
    etat_anti_crise = {}
    mode_anti_crise_actif = False
    obs_sans_trade = {}
    prix_cache = {}
    total_cash, valeur_totale_portefeuille, total_investi, positions_alpaca = 0.0, 0.0, 0.0, {}
    transactions_toutes = []
    systeme_etat = {"kill_switch": False}
    tz_ny = timezone("America/New_York")
    tz_bali = timezone("Asia/Jakarta")
    h_sys = datetime.now().strftime("%H:%M:%S")
    h_ny = datetime.now(tz_ny).strftime("%H:%M:%S")
    h_bali = datetime.now(tz_bali).strftime("%H:%M:%S")
    st.warning(f"Affichage partiel actif : {_err_bloc4}")

st.title("🤖 Tableau de Bord Autonome — Démonstration Slots & Agents")

h_col1, h_col2, h_col3, h_col4, h_col5 = st.columns(5)
h_col1.metric("💻 Heure Système", h_sys)
h_col2.metric("🗽 Heure New York", h_ny)
h_col3.metric("🏝️ Heure Bali (WITA)", h_bali)
h_col4.metric("🏛️ Clôture NY & Arbitrage", "15:59 EST")
h_col5.metric("🎯 Note Robot", f"{note_robot_flask:.2f} / 20", f"Série : {serie_20_jours_flask}/{requis_20_jours_flask}j")

nb_sig_24h = len(etat_anti_crise.get("signaux_normaux_24h", []))
nb_ac_24h = len(etat_anti_crise.get("signaux_anti_crise_24h", []))
if mode_anti_crise_actif:
    st.error(
        f"🚨 **MODE ANTI-CRISE : ACTIF** | Signaux 24h : `{nb_sig_24h}` | Signaux MSTR/DOGE 24h : `{nb_ac_24h}` | "
        f"Actifs mis en avant : **MSTR** & **DOGE/USD** | **GBP** & **CHF** grisés."
    )
else:
    st.success(
        f"🟢 **MODE ANTI-CRISE : INACTIF (MODE NORMAL)** | Signaux 24h : `{nb_sig_24h}` | "
        f"**GBP** & **CHF** actifs | **MSTR** & **DOGE/USD** en veille."
    )

reg_comp = obs_sans_trade.get("regimes_compteur", {}) if isinstance(obs_sans_trade, dict) else {}
regime_dominant = max(reg_comp.items(), key=lambda x: x[1])[0] if reg_comp else "EN ATTENTE"
st.caption(
    f"🧠 **Apprentissage Sans Trade** : Régime dominant `{regime_dominant}` | "
    f"Shadow évalués : `{obs_sans_trade.get('shadow_evalues', 0) if isinstance(obs_sans_trade, dict) else 0}` | "
    f"Faux positifs évités : `{obs_sans_trade.get('faux_positifs_evites', 0) if isinstance(obs_sans_trade, dict) else 0}` | "
    f"Opportunités manquées : `{obs_sans_trade.get('opportunites_manquees', 0) if isinstance(obs_sans_trade, dict) else 0}`"
)

st.markdown("---")

with st.sidebar:
    st.header("⚙️ Pilotage & Sécurité")
    if st.button("🔍 Forcer l'analyse intelligente", use_container_width=True):
        open(FICHIER_FORCE_ANALYSE, "w").close()
        st.success("Signal d'analyse envoyé au Worker.")
        st.rerun()

    if mode_anti_crise_actif:
        st.warning(f"🚨 **ANTI-CRISE ACTIF** ({nb_sig_24h} signaux / 24h)")
    else:
        st.info(f"🟢 **ANTI-CRISE INACTIF** ({nb_sig_24h} signaux / 24h)")

    st.caption(f"🧠 Régime hors-trade : `{regime_dominant}`")

    st.markdown("---")
    is_kill = isinstance(systeme_etat, dict) and systeme_etat.get("kill_switch", False)
    if is_kill:
        st.error("🔴 **SYSTÈME VERROUILLÉ (KILL-SWITCH)**")
    else:
        st.markdown("🟢 **Système armé (Sous commandement des Agents).**")

    st.markdown(f"💵 **Taux USD/EUR :** `{taux_actuel}`")
    menu_selection = st.radio(
        "Sélectionnez une vue :",
        [
            "📦 Suivi des Slots (Prix & Tendance)",
            "🧪 Analyse et Simulation",
            "📡 Observabilité & Latence",
            "📘 README Technique",
            "⚙️ Maintenance & Kill-Switch",
        ],
    )
    if st.button("🔄 Rafraîchir l'affichage", use_container_width=True):
        st.rerun()

# 3 métriques globales sans "Gains Cumulés ($)" et sans doublon "compte_1"
col1, col2, col3 = st.columns(3)
col1.metric("Capital Total (USD)", f"{valeur_totale_portefeuille:.2f} $")
col2.metric("Cash Disponible", f"{total_cash:.2f} $")
col3.metric("Actifs Investis", f"{total_investi:.2f} $")

st.markdown("---")


@st.fragment(run_every=15)
def fragment_suivi_des_slots():
    st.subheader("📦 Slots & Suivi du Marché en Temps Réel")

    slots_cfg_frag = [dict(s) for s in SLOTS_CONFIG_DEFAUT] + [dict(s) for s in SLOTS_CONFIG_ANTI_CRISE_DASH]
    slots_sync_frag = charger_json(FICHIER_ETAT_SLOTS, [])
    agents_dec_frag = charger_decisions_agents_depuis_vps()
    etat_ac_frag = obtenir_etat_anti_crise_dashboard(agents_dec_frag)
    mode_ac_frag = bool(etat_ac_frag.get("actif", False))
    obs_frag = charger_observations_sans_trade_dashboard()
    par_actif_obs = obs_frag.get("par_actif", {}) if isinstance(obs_frag.get("par_actif"), dict) else {}
    prix_cache_frag = obtenir_tous_les_prix_live()
    compte_frag = recuperer_compte_alpaca_reel()
    if compte_frag:
        cash_f, val_tot_f, _, pos_alpaca_f = compte_frag
    else:
        cash_f, val_tot_f, pos_alpaca_f = 0.0, 0.0, {}

    tx_j_f = charger_json(FICHIER_TRANSACTIONS, [])
    tx_m_f = charger_json(FICHIER_TRANSACTIONS_MEMOIRE, [])
    tx_toutes_f = (
        (tx_j_f if isinstance(tx_j_f, list) else [])
        + (tx_m_f if isinstance(tx_m_f, list) else [])
    )

    sync_dict = {item.get("Slot"): item for item in slots_sync_frag} if isinstance(slots_sync_frag, list) else {}

    if slots_cfg_frag:
        poches = ["Crypto", "S&P 500 / Devises", "Métaux & Macro", "Anti-Crise (MSTR / DOGE)"]
        hors_wall_street = est_hors_heures_wall_street()

        for poche_nom in poches:
            slots_poche = [s for s in slots_cfg_frag if s.get("Poche") == poche_nom]
            if not slots_poche:
                continue

            valeur_cash_poche, valeur_active_poche = 0.0, 0.0

            for s in slots_poche:
                slot_nom = s.get("Slot")
                ticker_alpaca = s.get("TickerAlpaca", "").upper()
                actif_slot = s.get("Actif", "")

                worker_info = sync_dict.get(slot_nom, {})
                etat_worker = worker_info.get("État", "")
                mode_achat_slot = determiner_mode_achat_actif(actif_slot, worker_info, tx_toutes_f, agents_dec_frag)
                achat_rapide = (mode_achat_slot == "ACHAT_RAPIDE")
                s["AchatRapide"] = achat_rapide
                s["ModeAchat"] = mode_achat_slot
                agent_info_slot = agents_dec_frag.get(actif_slot, {}) if isinstance(agents_dec_frag, dict) else {}
                s["TypeOrdreRobot"] = determiner_type_ordre_recommande_robot(actif_slot, mode_achat_slot, agent_info_slot, worker_info)

                pos_data = None
                for cle in (ticker_alpaca, actif_slot, ticker_alpaca.replace("/", "").replace("-", "")):
                    cle_clean = cle.upper().replace("/", "").replace("-", "")
                    if cle_clean in pos_alpaca_f:
                        pos_data = pos_alpaca_f[cle_clean]
                        break

                if pos_data:
                    s["Etat"] = "ACTIF"
                    s["QuantiteActive"] = pos_data["qty"]
                    s["PrixAchatMoyen"] = pos_data["avg_entry_price"]
                    s["CoursActuel"] = pos_data["current_price"]
                    s["ValeurTotale"] = pos_data["market_value"]
                    s["PnLBrut"] = pos_data["unrealized_pl"]
                    frais_est_pos = calculer_frais_operation(
                        actif=actif_slot,
                        montant_achat=pos_data["qty"] * pos_data["avg_entry_price"],
                        montant_vente=pos_data["market_value"],
                        est_cloture=True,
                        frais_explicites=None,
                    )
                    s["FraisEstimes"] = frais_est_pos
                    s["PnLNet"] = pos_data["unrealized_pl"] - frais_est_pos
                    s["CashDisponible"] = 0.0
                    mode_fige, cible_figee = verrouiller_mode_et_cible_position(
                        slot_nom=slot_nom,
                        actif_slot=actif_slot,
                        prix_achat=s.get("PrixAchatMoyen", 0.0),
                        quantite=s.get("QuantiteActive", 0.0),
                        worker_info=worker_info,
                        transactions_list=tx_toutes_f,
                        agents_dict=agents_dec_frag,
                    )
                    s["ModeAchat"] = mode_fige
                    s["AchatRapide"] = (mode_fige == "ACHAT_RAPIDE")
                    s["PrixVenteCible"] = cible_figee
                    valeur_active_poche += s["ValeurTotale"]
                else:
                    s["Etat"] = "CASH" if etat_worker == "CASH" else ("CASH" if s.get("Mode") not in ["RESERVE", "SURVEILLANCE"] else s.get("Mode"))
                    s["QuantiteActive"] = 0.0
                    s["PrixAchatMoyen"] = 0.0
                    s["PrixVenteCible"] = 0.0
                    s["PnLBrut"] = 0.0
                    s["FraisEstimes"] = 0.0
                    s["PnLNet"] = 0.0

                    cours_worker_str = str(worker_info.get("Cours", "")).replace(" $", "").strip()
                    try:
                        s["CoursActuel"] = float(cours_worker_str) if cours_worker_str else prix_cache_frag.get(ticker_alpaca, prix_cache_frag.get(f"{actif_slot}/USD", 100.0))
                    except Exception:
                        s["CoursActuel"] = prix_cache_frag.get(ticker_alpaca, prix_cache_frag.get(f"{actif_slot}/USD", 100.0))

                    if hors_wall_street and s.get("Actif") in ["ETH", "SOL"]:
                        s["CashDisponible"] = round(cash_f * (2 / 3), 2) if s.get("Actif") == "ETH" else round(cash_f * (1 / 3), 2)
                    else:
                        allocation_theorique = round(val_tot_f * s["Poids"], 2)
                        active_trading_slots_count = max(len([x for x in slots_cfg_frag if x.get("Mode") == "TRADING"]), 1)
                        s["CashDisponible"] = max(allocation_theorique, round(cash_f / active_trading_slots_count, 2)) if s["Etat"] == "CASH" else 0.0
                    s["ValeurTotale"] = s["CashDisponible"] if s["Etat"] == "CASH" else 0.0
                    valeur_cash_poche += s["ValeurTotale"]

            valeur_totale_poche = valeur_cash_poche + valeur_active_poche
            badge_poche_ac = " 🚨 [MIS EN AVANT - MODE ANTI-CRISE]" if (poche_nom == "Anti-Crise (MSTR / DOGE)" and mode_ac_frag) else (" 🌫️ [GRISÉ - MODE NORMAL]" if poche_nom == "Anti-Crise (MSTR / DOGE)" else "")
            st.markdown(f"### 📂 Poche : `{poche_nom}`{badge_poche_ac} — Total : **{valeur_totale_poche:.2f} $** | 💵 Cash : **{valeur_cash_poche:.2f} $** | 📈 Actif : **{valeur_active_poche:.2f} $**")

            for s in slots_poche:
                cours_actuel = s.get("CoursActuel", 0.0)
                prix_cible = s.get("PrixVenteCible", 0.0)
                prix_achat = s.get("PrixAchatMoyen", 0.0)
                mode_slot = s.get("Mode")
                actif_courant = str(s.get("Actif", "")).upper()
                achat_rapide_slot = s.get("AchatRapide", False)
                mode_achat_affiche = "⚡ ACHAT RAPIDE" if achat_rapide_slot else "🛡️ STANDARD"
                type_ordre_robot_affiche = s.get("TypeOrdreRobot", "AUTO")
                poche_slot = s.get("Poche")
                marche_ferme = (poche_slot in ["S&P 500 / Devises", "Métaux & Macro"] and hors_wall_street)

                est_grise = (mode_ac_frag and actif_courant in ("GBP", "CHF") and s.get("Etat") != "ACTIF") or (
                    (not mode_ac_frag) and actif_courant in ("MSTR", "DOGE") and s.get("Etat") != "ACTIF"
                )
                est_mis_en_evidence = (mode_ac_frag and actif_courant in ("MSTR", "DOGE"))

                dist_str = ""
                if prix_cible > 0 and cours_actuel > 0:
                    pct_restant = ((prix_cible - cours_actuel) / cours_actuel) * 100
                    dist_str = " 🔥 (OBJECTIF ATTEINT)" if pct_restant <= 0 else f" (Restant : +{pct_restant:.2f}%)"

                etat_libelle = "ACTIF" if s.get("Etat") == "ACTIF" else "CASH"
                tag_rapide = f" | {mode_achat_affiche} | Ordre: {type_ordre_robot_affiche}" if mode_slot == "TRADING" else ""
                prefixe_visuel = "🌫️ [GRISÉ]" if est_grise else ("🚨 [ACTIF ANTI-CRISE]" if est_mis_en_evidence else "➡️")
                titre_expander = f"{prefixe_visuel} | {s.get('Slot')} | Actif: {s.get('Actif')} | État: {etat_libelle}{tag_rapide} | Cours: {cours_actuel:.2f} $"

                with st.expander(titre_expander, expanded=est_mis_en_evidence):
                    if est_grise:
                        st.caption("🌫️ Slot grisé : remplacé par MSTR / DOGE en mode anti-crise ou en veille hors mode anti-crise.")
                    if est_mis_en_evidence:
                        if actif_courant == "MSTR":
                            st.info("🚨 **MSTR mis en évidence** : fenêtre US 09:30–16:00 EST (15:30–22:00 Paris).")
                        elif actif_courant == "DOGE":
                            st.info("🚨 **DOGE/USD mis en évidence** : actif 24/7 avec détection d'impulsion & suivi dynamique.")
                    c1, c2, c3, c4 = st.columns(4)
                    c1.markdown(f"**Cours Réel :** `{cours_actuel:.2f} $`")
                    c2.markdown(f"**Prix d'Achat :** `{prix_achat:.2f} $`" if prix_achat > 0 else "**Prix d'Achat :** N/A")
                    c3.markdown(f"**Quantité :** `{s.get('QuantiteActive', 0.0)}`")
                    label_cible = "🎯 Cible Rapide (Impulsion)" if achat_rapide_slot else "🎯 Cible Dynamique"
                    c4.markdown(f"**{label_cible} :** `{prix_cible:.2f} $`{dist_str}" if prix_cible > 0 else f"**{label_cible} :** N/A")
                    if s.get("Etat") == "ACTIF":
                        st.markdown(
                            f"📊 **PnL Brut :** `{s.get('PnLBrut', 0.0):+.2f} $` | "
                            f"**Frais :** `{s.get('FraisEstimes', 0.0):.2f} $` | "
                            f"**PnL Net :** `{s.get('PnLNet', 0.0):+.2f} $` | "
                            f"**Ordre Robot :** `{type_ordre_robot_affiche}`"
                        )
                    st.markdown("---")
                    col_j1, col_j2 = st.columns(2)
                    col_j1.markdown(f"🏛️ **Mode Slot :** `{mode_slot}` | **Type d'Achat :** `{mode_achat_affiche}` | **Ordre :** `{type_ordre_robot_affiche}`")
                    if marche_ferme and mode_slot == "TRADING":
                        col_j2.markdown("⚖️ **Statut :** `Attente ouverture bourse`")
                    else:
                        etat_txt = "Actif sur le marché" if s.get("Etat") == "ACTIF" else "CASH (En attente de signal)"
                        col_j2.markdown(f"⚖️ **Statut :** `{etat_txt}`")
                    if s.get("Etat") == "CASH":
                        st.markdown(f"💵 **Cash Alloué sur ce Slot :** `{s.get('CashDisponible', 0.0):.2f} $`")

                    info_obs_act = par_actif_obs.get(actif_courant, {}) if isinstance(par_actif_obs, dict) else {}
                    regs_act = info_obs_act.get("regimes", {}) if isinstance(info_obs_act.get("regimes"), dict) else {}
                    if regs_act or info_obs_act:
                        reg_act_dom = max(regs_act.items(), key=lambda x: x[1])[0] if regs_act else "N/A"
                        st.caption(
                            f"🧠 **Régime observé ({actif_courant}) :** `{reg_act_dom}` | "
                            f"Obs : `{info_obs_act.get('observations', 0)}` | "
                            f"Faux positifs évités : `{info_obs_act.get('faux_positifs_evites', 0)}` | "
                            f"Opportunités manquées : `{info_obs_act.get('opportunites_manquees', 0)}`"
                        )
            st.markdown("")


zone_principale = st.empty()

with zone_principale.container():
    if menu_selection == "📦 Suivi des Slots (Prix & Tendance)":
        try:
            fragment_suivi_des_slots()
        except Exception as _err_frag_slots:
            st.warning(f"Avertissement rendu slots : {_err_frag_slots}")

    elif menu_selection == "🧪 Analyse et Simulation":
        rendre_onglet_analyse_et_simulation(
            obs_source=obs_sans_trade,
            agents_source=agents_decisions,
            mode_ac_source=mode_anti_crise_actif,
        )

    elif menu_selection == "📡 Observabilité & Latence":
        rendre_observabilite_et_latence(
            base_dir=BASE_DIR,
            api_base_url=_lire_secret_patch("API_URL", "https://robot-trading-ala5.onrender.com"),
            worker_base_url=URL_API_VPS_BASE,
        )

    elif menu_selection == "📘 README Technique":
        rendre_onglet_readme_technique()

    elif menu_selection == "⚙️ Maintenance & Kill-Switch":
        st.subheader("🛠️ Panneau Options Avancées & Maintenance")
        col_m1, col_m2 = st.columns(2)
        with col_m1:
            if st.button("🔌 Test de connexion API", use_container_width=True):
                st.success(f"Connexion active. Cash : {total_cash:.2f}$ | Valeur totale : {valeur_totale_portefeuille:.2f}$")
        with col_m2:
            st.info("⚡ Les ordres d'achat et de vente (LIMIT / MARKET) sont gérés par le Worker centralisé.")

        st.markdown("---")
        st.subheader("🚨 Contrôle du Kill-Switch de Sécurité")
        is_kill = isinstance(systeme_etat, dict) and systeme_etat.get("kill_switch", False)
        st.markdown(f"État actuel du système : **{'VERROUILLÉ (Arrêté)' if is_kill else 'ACTIF (En cours)'}**")
        code_saisi = st.text_input("Entrez le code secret pour basculer le Kill-Switch :", type="password")
        col_ks1, col_ks2 = st.columns(2)
        with col_ks1:
            if st.button("🔴 Activer le Kill-Switch (Urgence)", use_container_width=True):
                if code_saisi == "Lau0474755155":
                    with open(FICHIER_SYSTEME_ETAT, "w", encoding="utf-8") as f:
                        json.dump({"kill_switch": True, "raison": "Activation manuelle"}, f, indent=4)
                    st.success("Kill-Switch activé avec succès.")
                    st.rerun()
                else:
                    st.error("Code secret incorrect !")
        with col_ks2:
            if st.button("🟢 Désactiver / Relancer le Robot", use_container_width=True):
                if code_saisi == "Lau0474755155":
                    with open(FICHIER_SYSTEME_ETAT, "w", encoding="utf-8") as f:
                        json.dump({"kill_switch": False, "raison": "Relance manuelle"}, f, indent=4)
                    st.success("Système relancé avec succès !")
                    st.rerun()
                else:
                    st.error("Code secret incorrect !")