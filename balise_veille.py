from machine import Pin, ADC, WDT
from neopixel import NeoPixel
from umqtt.simple import MQTTClient
import machine
import network
import json
import dht
import time

from config import NOM_WIFI, MOT_DE_PASSE, BROKER

# Ce fichier s'appelle main.py sur la carte : il est relancé depuis le début à chaque réveil.

# --- Réglages ---
INTERVALLE = 60       # secondes entre le début de deux cycles
DELAI_WIFI = 10       # secondes maximum pour se connecter au Wi-Fi

debut = time.ticks_ms()                # pour mesurer la durée de la partie active

capteur = dht.DHT11(Pin(3))
air = ADC(Pin(2))
air.atten(ADC.ATTN_11DB)
led = NeoPixel(Pin(8), 1)
bouton = Pin(9, Pin.IN, Pin.PULL_UP)   # bouton BOOT : 0 = appuyé
wifi = network.WLAN(network.STA_IF)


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


def decider(t, h, a):
    # Une note par mesure, l'état = la plus mauvaise, la cause = les mesures pas Good
    e_air = etat_air(a)
    e_temp = etat_temperature(t)
    e_hum = etat_humidite(h)
    notes = [e_air, e_temp, e_hum]
    if "Poor" in notes:
        etat = "Poor"
    elif "Moderate" in notes:
        etat = "Moderate"
    else:
        etat = "Good"
    causes = []
    if e_air != "Good":
        causes.append("air")
    if e_temp != "Good":
        causes.append("temperature")
    if e_hum != "Good":
        causes.append("humidite")
    if len(causes) == 0:
        return etat, "aucune"
    return etat, ", ".join(causes)


# --- Les étapes du cycle ---
def couleur(r, g, b):
    led[0] = (r, g, b)
    led.write()


def sortie_de_secours():
    # LED bleue 3 s : si BOOT est appuyé pendant ce temps, on renvoie True
    couleur(0, 0, 20)
    fin = time.ticks_add(time.ticks_ms(), 3000)
    while time.ticks_diff(fin, time.ticks_ms()) > 0:
        if bouton.value() == 0:
            couleur(0, 0, 0)
            return True
        time.sleep_ms(50)
    couleur(0, 0, 0)
    return False


def lire_dht11():
    # Trois essais, espacés de 2 s
    for essai in range(1, 4):
        try:
            capteur.measure()
            return capteur.temperature(), capteur.humidity()
        except OSError:
            print("DHT11 : essai", essai, "raté")
            time.sleep(2)
    raise OSError("le capteur de température ne répond pas (vérifier les fils)")


def lire_air():
    # Moyenne de 10 lectures, pour lisser le bruit
    total = 0
    for i in range(10):
        total += air.read()
        time.sleep_ms(10)
    return total // 10


def montrer_etat(etat):
    # LED dans la couleur de l'état ; elle sera éteinte juste avant de dormir
    if etat == "Poor":
        couleur(20, 0, 0)
    elif etat == "Moderate":
        couleur(20, 15, 0)
    else:
        couleur(0, 20, 0)


def connecter_wifi():
    # Au plus DELAI_WIFI secondes, sinon erreur
    wifi.active(True)
    wifi.connect(NOM_WIFI, MOT_DE_PASSE)
    fin = time.ticks_add(time.ticks_ms(), DELAI_WIFI * 1000)
    while not wifi.isconnected():
        if time.ticks_diff(fin, time.ticks_ms()) <= 0:
            raise OSError("Wi-Fi : pas de connexion après " + str(DELAI_WIFI) + " s")
        time.sleep_ms(200)
    print("Wi-Fi OK :", wifi.ifconfig()[0])


def envoyer(mesure):
    # MQTT : connexion, publication, déconnexion propre
    client = MQTTClient("balise", BROKER)
    client.connect()
    client.publish(b"balise/mesures", json.dumps(mesure).encode())
    client.disconnect()
    print("Envoyé :", mesure)


def faire_un_cycle():
    # 2. Chien de garde : si le programme se bloque 30 s, la carte redémarre
    chien = WDT(timeout=30000)

    # 3 à 7. Mesurer, décider, envoyer. Toute erreur est affichée, jamais bloquante.
    try:
        t, h = lire_dht11()
        a = lire_air()
        etat, cause = decider(t, h, a)
        print("Air :", a, "| T :", t, "°C | H :", h, "% | BALISE :", etat, "| Cause :", cause)
        montrer_etat(etat)
        chien.feed()        # « tout va bien » : on remet le compte à rebours à 30 s
        connecter_wifi()
        chien.feed()
        envoyer({"temperature": t, "humidite": h, "air": a, "etat": etat, "cause": cause})
    except Exception as erreur:
        print("ERREUR :", erreur, "-> on se rendort")

    # 8. Éteindre la LED, couper le Wi-Fi, puis dormir le reste de la minute
    couleur(0, 0, 0)
    wifi.active(False)
    duree_active = time.ticks_diff(time.ticks_ms(), debut) / 1000
    attente = max(INTERVALLE - duree_active, 1)
    print("Partie active :", duree_active, "s -> deep sleep pendant", attente, "s")
    time.sleep_ms(100)                       # laisser le temps au texte de partir
    machine.deepsleep(int(attente * 1000))   # la carte s'éteint ; au réveil, tout recommence en haut


# ================= Le programme : une seule fois, de haut en bas =================

# 1. Pourquoi la carte vient de démarrer ?
cause_demarrage = machine.reset_cause()
if cause_demarrage == machine.DEEPSLEEP_RESET:
    print("Démarrage : réveil après un deep sleep")
elif cause_demarrage == machine.PWRON_RESET:
    print("Démarrage : mise sous tension")
elif cause_demarrage == machine.WDT_RESET:
    print("Démarrage : redémarrage par le chien de garde (un blocage a eu lieu)")
else:
    print("Démarrage : autre cause, par exemple RESET (code", cause_demarrage, ")")

# 0. Sortie de secours, seulement après un vrai démarrage (pas après un réveil)
if cause_demarrage != machine.DEEPSLEEP_RESET and sortie_de_secours():
    print("Bouton BOOT appuyé : pas de sommeil, la main est rendue à Thonny")
else:
    faire_un_cycle()   # étapes 2 à 8, se termine par le deep sleep
