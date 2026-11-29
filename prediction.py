import os
import time
from datetime import datetime, timedelta
import psycopg
from dotenv import load_dotenv

HORIZON = 10          # on prévoit l'état dans 10 minutes
FENETRE = 10          # on regarde les 10 dernières minutes
MINUTES_MINI = 5      # en dessous de 5 minutes de mesures, on ne prédit rien

# Valeurs physiquement possibles (min, max) : la droite ne doit pas en sortir
BORNES = {"temperature": (-10, 50), "humidite": (0, 100), "air": (0, 4095)}


# --- Mêmes règles que balise.py ---
def etat_air(v):
    if v < 500:
        return "Good"
    elif v < 1000:
        return "Moderate"
    else:
        return "Poor"


def etat_temperature(t):
    if 19 <= t <= 26:
        return "Good"
    elif 17 <= t <= 28:
        return "Moderate"
    else:
        return "Poor"


def etat_humidite(h):
    if 30 <= h <= 60:
        return "Good"
    elif 20 <= h <= 70:
        return "Moderate"
    else:
        return "Poor"


def etat_et_cause(t, h, a):
    # Une note par mesure, puis la plus mauvaise des trois
    notes = {"air": etat_air(a), "temperature": etat_temperature(t), "humidite": etat_humidite(h)}
    if "Poor" in notes.values():
        etat = "Poor"
    elif "Moderate" in notes.values():
        etat = "Moderate"
    else:
        etat = "Good"
    # Cause : les mesures qui ne sont pas Good (même ordre que balise.py)
    causes = [nom for nom, note in notes.items() if note != "Good"]
    return etat, ", ".join(causes) if causes else "aucune"


# --- Régression linéaire (moindres carrés) ---
def droite(xs, ys):
    # Renvoie la pente et l'ordonnée à l'origine de la droite y = pente * x + origine
    mx = sum(xs) / len(xs)
    my = sum(ys) / len(ys)
    haut = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    bas = sum((x - mx) ** 2 for x in xs)
    pente = haut / bas
    return pente, my - pente * mx


def predire(base, maintenant):
    # 1. Moyennes par minute des 10 dernières minutes
    #    (pas de fonction sur date_heure dans le WHERE : TimescaleDB ne lit que les bons chunks)
    lignes = base.execute(
        "SELECT time_bucket('1 minute', date_heure) AS minute, "
        "avg(temperature), avg(humidite), avg(air) "
        "FROM mesures "
        "WHERE date_heure > %s - make_interval(mins => %s) AND date_heure <= %s "
        "GROUP BY minute ORDER BY minute",
        (maintenant, FENETRE, maintenant),
    ).fetchall()

    if len(lignes) < MINUTES_MINI:
        return None   # pas assez de mesures récentes

    # 2. x = minutes depuis la première minute, y = la mesure
    debut = lignes[0][0]
    xs = [(minute - debut).total_seconds() / 60 for minute, _, _, _ in lignes]
    date_prevue = maintenant + timedelta(minutes=HORIZON)
    x_futur = (date_prevue - debut).total_seconds() / 60

    # 3a. Tendance : une droite par mesure, prolongée jusqu'à x_futur
    # 3b. Persistance : rien ne change, on garde la moyenne de la dernière minute
    tendance, persistance, pentes = {}, {}, {}
    for i, nom in [(1, "temperature"), (2, "humidite"), (3, "air")]:
        ys = [float(ligne[i]) for ligne in lignes]
        pente, origine = droite(xs, ys)
        tendance[nom] = pente * x_futur + origine
        persistance[nom] = ys[-1]
        pentes[nom] = pente

    return [
        faire_prevision(maintenant, date_prevue, tendance, "tendance", pentes),
        faire_prevision(maintenant, date_prevue, persistance, "persistance"),
    ]


def faire_prevision(maintenant, date_prevue, valeurs, methode, pentes=None):
    # 4. Borner chaque valeur, puis calculer l'état prévu avec les règles de la balise
    for nom, (mini, maxi) in BORNES.items():
        valeurs[nom] = min(max(valeurs[nom], mini), maxi)
    t = round(valeurs["temperature"], 1)
    h = round(valeurs["humidite"], 1)
    a = round(valeurs["air"])
    etat, cause = etat_et_cause(t, h, a)
    return {
        "date_calcul": maintenant, "date_prevue": date_prevue, "methode": methode,
        "temperature_prevue": t, "humidite_prevue": h, "air_prevu": a,
        "etat_prevu": etat, "cause_prevue": cause, "pentes": pentes,
    }


def enregistrer(base, p):
    base.execute(
        "INSERT INTO predictions (date_calcul, date_prevue, temperature_prevue, humidite_prevue, "
        "air_prevu, etat_prevu, cause_prevue, methode) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
        (p["date_calcul"], p["date_prevue"], p["temperature_prevue"], p["humidite_prevue"],
         p["air_prevu"], p["etat_prevu"], p["cause_prevue"], p["methode"]),
    )


def afficher(p):
    texte = (f"[{p['date_calcul']:%H:%M:%S}] {p['methode']:<11} pour {p['date_prevue']:%H:%M} : "
             f"air {p['air_prevu']}, T {p['temperature_prevue']} °C, H {p['humidite_prevue']} % "
             f"-> {p['etat_prevu']} (cause : {p['cause_prevue']})")
    if p["pentes"]:
        texte += (f"  | pentes/min : air {p['pentes']['air']:+.1f}, "
                  f"T {p['pentes']['temperature']:+.2f}, H {p['pentes']['humidite']:+.2f}")
    print(texte)


if __name__ == "__main__":
    # --- Connexion à PostgreSQL (comme recepteur.py) ---
    load_dotenv()
    base = psycopg.connect(
        host="127.0.0.1",
        port=5432,
        dbname="balise",
        user="balise",
        password=os.environ["POSTGRES_PASSWORD"],
        autocommit=True,
    )
    print("Connecté à PostgreSQL. Une prévision par minute (Ctrl+C pour arrêter)")

    while True:
        previsions = predire(base, datetime.now().astimezone())
        if previsions is None:
            print("Pas assez de mesures récentes (moins de 5 minutes) : pas de prévision")
        else:
            for p in previsions:        # une ligne 'tendance' et une ligne 'persistance'
                enregistrer(base, p)
                afficher(p)
        time.sleep(60)
