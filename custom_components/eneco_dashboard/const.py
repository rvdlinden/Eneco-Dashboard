"""Constanten voor Eneco Dashboard."""

DOMAIN = "eneco_dashboard"
STATIC_URL = "/eneco_dashboard_static"
WEBCOMPONENT = "eneco-dashboard-panel"
URL_PATH = "eneco"

# Meters
CONF_AFNAME = "afname_sensoren"
CONF_TERUG = "teruglever_sensoren"
# Afrekenperiode
CONF_AFREKENDAG = "afrekendag"
CONF_AFREKENMAAND = "afrekenmaand"
CONF_TERMIJN = "termijnbedrag"
# Tarieven
CONF_SYSTEEMBEHEERDER = "systeembeheerder"
CONF_EIGEN_SYSTEEMBEHEER = "eigen_systeembeheer"
CONF_AANVULLING = "tarieven_aanvulling"
# Prijsbronnen
CONF_NORDPOOL = "nordpool_entry"
CONF_GEBIED = "gebied"
CONF_ENERGYZERO = "energyzero_entry"
CONF_PRIJS_SENSOR = "prijs_sensor"
CONF_PRIJS_SENSOR_SOORT = "prijs_sensor_soort"
# HappyPower
CONF_HP_AAN = "happypower"
CONF_HP_DAG = "happypower_dag"
CONF_HP_START = "happypower_start"
CONF_HP_EIND = "happypower_eind"
CONF_HP_VANAF = "happypower_vanaf"
CONF_HP_MAX = "happypower_max_per_uur"
CONF_HP_EERDER = "happypower_eerder"
CONF_HP_AGENDA = "happypower_agenda"
CONF_HP_AGENDA_TEKST = "happypower_agenda_tekst"
HP_AGENDA = "agenda"   # waarde van happypower_dag: momenten uit de agenda halen
# Paneel
CONF_TITLE = "sidebar_title"
CONF_ICON = "sidebar_icon"
CONF_ADMIN_ONLY = "require_admin"

EIGEN = "eigen"
PRIJS_SOORTEN = ["markt_excl_btw", "markt_incl_btw", "eneco_all_in"]

DEFAULTS = {
    CONF_AFNAME: [],
    CONF_TERUG: [],
    CONF_AFREKENDAG: 1,
    CONF_AFREKENMAAND: 1,
    CONF_TERMIJN: 0.0,
    CONF_SYSTEEMBEHEERDER: "stedin_3x25",
    CONF_EIGEN_SYSTEEMBEHEER: "",
    CONF_AANVULLING: {},
    CONF_NORDPOOL: None,
    CONF_GEBIED: "NL",
    CONF_ENERGYZERO: None,
    CONF_PRIJS_SENSOR: None,
    CONF_PRIJS_SENSOR_SOORT: "markt_excl_btw",
    CONF_HP_AAN: False,
    CONF_HP_DAG: 6,
    CONF_HP_START: "01:00:00",
    CONF_HP_EIND: "02:30:00",
    CONF_HP_VANAF: None,
    CONF_HP_MAX: 2.5,
    CONF_HP_EERDER: [],
    CONF_HP_AGENDA: None,
    CONF_HP_AGENDA_TEKST: "HappyPower",
    CONF_TITLE: "Eneco",
    CONF_ICON: "mdi:lightning-bolt-circle",
    CONF_ADMIN_ONLY: False,
}

UPDATE_MINUTEN = 15
NORDPOOL_MAX_DAGEN_TERUG = 60   # de Nord Pool-actie geeft prijzen van maximaal ~2 maanden terug
MAX_PRIJSDAGEN_PER_RONDE = 31  # zo vult de cache zich geleidelijk, zonder de API te belasten
