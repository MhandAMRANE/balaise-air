# Balise de qualité de l'air intérieur

Projet IoT — Master Data Engineering.

La balise mesure la **température**, l'**humidité** et un **indicateur de qualité de l'air**.
Elle affiche l'état de la pièce sur sa LED (🟢 Good / 🟡 Moderate / 🔴 Poor) et envoie ses
mesures en **MQTT** vers un PC, qui les **enregistre dans PostgreSQL** et les affiche dans **Grafana**.

```
Capteurs → ESP32-C6 → Wi-Fi / MQTT → Mosquitto (Docker) → recepteur.py → PostgreSQL + TimescaleDB (Docker) → Grafana (Docker)
```

**Niveau minimum atteint** : capteurs + ESP32 + LED + Wi-Fi + MQTT + dashboard.
**Niveau normal** : stockage des données dans une base PostgreSQL et historique (courbes Grafana).

---

## 1. Les fichiers

### Sur la carte (Thonny + MicroPython)

| Fichier | Rôle |
|---|---|
| **`balise.py`** | **Programme final** : mesure, décide l'état, allume la LED, envoie au PC (mode continu, toutes les 5 s) |
| `balise_veille.py` | Même balise en **mode économie d'énergie** : une mesure par minute, deep sleep entre deux mesures |
| `config.py` | Nom du Wi-Fi, mot de passe, IP du PC — **privé, jamais sur GitHub** |
| `config_exemple.py` | Modèle à copier en `config.py` |

### Sur le PC (VS Code + Python + Docker)

| Fichier | Rôle |
|---|---|
| `docker-compose.yml` | Lance Mosquitto, PostgreSQL + TimescaleDB, Grafana et pgAdmin |
| `mosquitto.conf` | Réglages du broker MQTT (utilisé par le conteneur Mosquitto) |
| `init.sql` | Au premier démarrage : active TimescaleDB, crée les tables `mesures` et `predictions` (hypertables découpées par jour) |
| **`recepteur.py`** | Reçoit les messages MQTT et les enregistre dans la table `mesures` |
| **`prediction.py`** | Chaque minute, prévoit l'état dans 10 minutes et l'enregistre dans la table `predictions` |
| `requetes/mae.sql` | Compare les prévisions aux mesures réelles (erreur moyenne, état juste, rappel, fausses alertes) |
| `grafana/` | Source de données et tableau de bord Grafana, chargés automatiquement |
| `.env` | Mots de passe de PostgreSQL et pgAdmin — **privé, jamais sur GitHub** |

---

## 2. Le matériel

- Carte **ESP32-C6-DevKitM-1** (LED RGB intégrée sur la broche 8)
- Capteur **Grove Temperature & Humidity v1.0** (DHT11)
- Capteur **Grove Air Quality Sensor v1.3** (indicateur de pollution : COV, fumée, alcool…)
- Breadboard, fils, câble **USB-C de données** (un câble « charge seule » ne marche pas)

### Câblage

Les deux capteurs ont le même connecteur Grove. Le 3V3 et le GND de la carte sont partagés
grâce aux colonnes des bords de la breadboard (une colonne pour le 3V3, une pour le GND).

| Fil Grove | Capteur température (DHT11) | Capteur d'air |
|---|---|---|
| Noir (GND) | GND | GND |
| Rouge (VCC) | 3V3 | 3V3 |
| Jaune (SIG) | **broche 3** | **broche 2** |
| Blanc (NC) | rien | rien |

⚠️ Ne jamais mettre le 3V3 et le GND dans la même colonne ou la même rangée : court-circuit.
⚠️ Toujours débrancher l'USB avant de modifier le câblage.

---

## 3. Comment la balise décide

Chaque mesure reçoit une note, puis la balise prend **la plus mauvaise des trois**.

| Mesure | Good | Moderate | Poor |
|---|---|---|---|
| Air (valeur brute 0–4095) | moins de 500 | 500 à 1000 | 1000 ou plus |
| Température | 19 à 26 °C | 17–19 ou 26–28 °C | moins de 17 ou plus de 28 °C |
| Humidité | 30 à 60 % | 20–30 ou 60–70 % | moins de 20 ou plus de 70 % |

- **État de la balise** : s'il y a au moins un Poor → Poor ; sinon s'il y a au moins un Moderate → Moderate ; sinon → Good.
- **Cause** : la liste des mesures qui ne sont pas Good (ou « aucune »).
- **Seuils de l'air** : choisis à partir de nos mesures. Air normal ≈ 200 à 330, avec du parfum > 2000.
  Le capteur d'air n'est **pas** un capteur de CO₂ : c'est un **indicateur** de pollution, sans unité.
- Si le capteur de température ne répond pas, la balise affiche une erreur, éteint la LED et s'arrête.

Grafana **ne recalcule pas** l'état : il affiche celui envoyé par la balise.
La LED et le tableau de bord affichent donc toujours la même chose.
Les couleurs des valeurs dans Grafana utilisent les mêmes seuils que le tableau ci-dessus.

### Message envoyé par la balise (topic `balise/mesures`, toutes les 5 s)

```json
{"temperature": 23, "humidite": 37, "air": 272, "etat": "Good", "cause": "aucune"}
```

La date et l'heure sont ajoutées par le PC (`recepteur.py`), car la carte ne connaît pas l'heure.
Elles sont enregistrées comme un **instant exact, avec le fuseau horaire** (`TIMESTAMPTZ`) :
PostgreSQL sait que 14h à Paris correspond à 13h UTC (12h UTC en été). Grafana les affiche dans l'heure du navigateur.

### Table `mesures` (PostgreSQL + TimescaleDB)

| Colonne | Type | Contenu |
|---|---|---|
| `id` | SERIAL | Numéro de la mesure |
| `date_heure` | TIMESTAMPTZ | Date et heure du PC, avec le fuseau horaire |
| `temperature` | REAL | °C |
| `humidite` | REAL | % |
| `air` | INTEGER | Valeur brute du capteur d'air |
| `etat` | VARCHAR(10) | Good / Moderate / Poor |
| `cause` | VARCHAR(50) | Mesures qui ne sont pas Good, ou « aucune » |

Clé primaire : `(id, date_heure)` — TimescaleDB impose que la colonne de temps fasse partie de la clé.

### TimescaleDB : une hypertable découpée par jour

`mesures` est une **hypertable** : TimescaleDB range automatiquement les mesures dans un **morceau (chunk) par jour**
(`create_hypertable('mesures', by_range('date_heure', INTERVAL '1 day'))` dans `init.sql`).
Une requête sur une plage horaire ne lit **que le morceau du jour concerné**, même quand l'historique grossit
(une mesure toutes les 5 s ≈ 17 000 lignes par jour). Les jours sont découpés à minuit UTC (1h du matin à Paris en hiver).

Pour lancer ces requêtes : pgAdmin (*Tools → Query Tool*), ou dans un terminal :
`docker compose exec postgres psql -U balise -d balise`

**Lister les morceaux :**
```sql
SELECT show_chunks('mesures');

-- avec les dates de début et de fin de chaque morceau
SELECT chunk_name, range_start, range_end
FROM timescaledb_information.chunks
WHERE hypertable_name = 'mesures'
ORDER BY range_start;
```

**Une plage horaire** (de 14h à 15h, heure de Paris, le 12 novembre 2026) :
```sql
SELECT date_heure AT TIME ZONE 'Europe/Paris' AS heure_paris, temperature, humidite, air, etat, cause
FROM mesures
WHERE date_heure >= '2026-11-12 14:00 Europe/Paris'
  AND date_heure <  '2026-11-12 15:00 Europe/Paris'
ORDER BY date_heure;
```
Le filtre porte directement sur la colonne `date_heure` (sans calcul dessus) : c'est ce qui permet à TimescaleDB
d'écarter les autres jours. On le vérifie en ajoutant `EXPLAIN` devant la requête : le plan ne contient qu'un seul
morceau (`_hyper_1_..._chunk`). La conversion `AT TIME ZONE` ne sert qu'à l'**affichage**, dans le `SELECT`.

**Moyennes par tranches de 5 minutes** (`time_bucket`), sur la dernière heure :
```sql
SELECT time_bucket('5 minutes', date_heure) AT TIME ZONE 'Europe/Paris' AS tranche,
       round(avg(temperature)::numeric, 1) AS temperature_moy,
       round(avg(humidite)::numeric, 1)    AS humidite_moy,
       round(avg(air)::numeric)            AS air_moy,
       count(*)                            AS nb_mesures
FROM mesures
WHERE date_heure > now() - INTERVAL '1 hour'
GROUP BY 1
ORDER BY 1;
```

**Résumé par jour** (jours de Paris) :
```sql
SELECT (time_bucket('1 day', date_heure, 'Europe/Paris') AT TIME ZONE 'Europe/Paris')::date AS jour,
       count(*)                                   AS nb_mesures,
       round(avg(temperature)::numeric, 1)        AS temperature_moy,
       min(temperature)                           AS temperature_min,
       max(temperature)                           AS temperature_max,
       round(avg(humidite)::numeric, 1)           AS humidite_moy,
       max(air)                                   AS air_max,
       count(*) FILTER (WHERE etat = 'Poor')      AS nb_poor
FROM mesures
GROUP BY 1
ORDER BY 1;
```

---

## 4. Installation (une seule fois)

### Carte

1. Installer **Thonny**. *Outils → Options → Interpréteur* : **MicroPython (ESP32)** + port COM de la carte.
2. *Installer ou mettre à jour MicroPython (esptool)* : famille **ESP32-C6**, variante **Espressif • ESP32-C6**.
3. Vérifier la bibliothèque MQTT dans la console de Thonny : `from umqtt.simple import MQTTClient`.
4. Copier `config_exemple.py` en `config.py`, le remplir, puis enregistrer **`config.py` et `balise.py`** sur la carte.

### PC

1. Installer **Docker Desktop** et le lancer.
2. Installer les bibliothèques Python :
   ```powershell
   pip install paho-mqtt "psycopg[binary]" python-dotenv
   ```
3. Créer le fichier `.env` à côté de `docker-compose.yml` (choisir ses propres mots de passe) :
   ```
   POSTGRES_PASSWORD=un_mot_de_passe
   PGADMIN_PASSWORD=un_autre_mot_de_passe
   DISCORD_WEBHOOK_URL=https://discord.com/api/webhooks/...
   SMTP_USER=adresse.expediteur@gmail.com
   SMTP_PASSWORD=motdepassedapplication
   ALERT_EMAIL_TO=adresse.destinataire@gmail.com
   ```
   Pour `SMTP_PASSWORD` : activer la validation en deux étapes du compte Google, puis créer un
   **mot de passe d'application** sur https://myaccount.google.com/apppasswords (16 lettres, sans espaces).
   Ce n'est pas le mot de passe Gmail normal ; il se garde comme un mot de passe.
   Pour l'URL Discord : dans le salon, *Modifier le salon → Intégrations → Webhooks → Nouveau webhook
   → Copier l'URL du webhook*. Elle se garde comme un mot de passe.
4. Autoriser le port MQTT dans le pare-feu (PowerShell **administrateur**) :
   ```powershell
   New-NetFirewallRule -DisplayName "Mosquitto MQTT" -Direction Inbound -Protocol TCP -LocalPort 1883 -Action Allow
   ```
5. Si **Mosquitto** ou **PostgreSQL** sont aussi installés sur Windows, ils prennent les ports 1883 et 5432
   et empêchent Docker de démarrer. Les arrêter, et passer PostgreSQL en démarrage manuel (PowerShell **administrateur**) :
   ```powershell
   Set-Service postgresql-x64-18 -StartupType Manual
   ```

### `mosquitto.conf`

```
listener 1883
allow_anonymous true
```

- `listener 1883` : écouter sur le port 1883, sur toutes les connexions du PC (y compris le Wi-Fi).
- `allow_anonymous true` : accepter les connexions sans identifiant.
  Pratique pour le projet, mais pas sécurisé (amélioration possible : mots de passe + TLS).

Ce fichier est **indispensable** : `docker-compose.yml` le monte dans le conteneur Mosquitto.
Sans lui, Mosquitto 2 n'accepte que les connexions venant de son propre conteneur.

### Réseau

- Utiliser le **partage de connexion du téléphone** en **2,4 GHz**
  (iPhone : activer « Maximiser la compatibilité »). L'ESP32 ne voit pas le 5 GHz.
- Le **PC et la carte doivent être sur le même réseau**.
- Dans `config.py`, remplir `NOM_WIFI`, `MOT_DE_PASSE` et `BROKER` (adresse IP du PC).

---

## 5. Trouver l'adresse du broker (IP du PC)

```powershell
ipconfig
```

Prendre l'**Adresse IPv4** de la section **« Carte réseau sans fil Wi-Fi »**.
Avec un partage iPhone, elle commence par `172.20.10.` et la passerelle est `172.20.10.1`.

Ignorer les cartes virtuelles : vEthernet (Default Switch), VMware, **vEthernet (WSL)** (piège : `172.20.16.1`).

Commande plus rapide :
```powershell
Get-NetIPAddress -AddressFamily IPv4 -InterfaceAlias "Wi-Fi" | Select-Object IPAddress
```

---

## 6. Lancer le projet (à chaque séance, dans cet ordre)

| # | Où | Commande | Ce qu'on doit voir |
|---|---|---|---|
| 1 | Téléphone + PC | Partage activé, PC connecté dessus | — |
| 2 | Terminal | `ipconfig` → corriger `BROKER` dans `config.py` si l'IP a changé | IPv4 en `172.20.10.x` |
| 3 | Terminal 1 | `docker compose up -d` | 4 conteneurs `Started` ou `Running` |
| 4 | Terminal 2 | `python recepteur.py` | `Connecté à PostgreSQL` puis `Connecté au broker` |
| 5 | Navigateur | http://localhost:3000 → *Dashboards* → **Balise qualité de l'air** | le tableau de bord |
| 6 | Thonny | **Stop**, puis ▶ sur `balise.py` | `Wi-Fi OK`, `Connecté au broker`, puis les mesures |
| 7 | Terminal 3 (facultatif) | `python prediction.py` | une ligne `tendance` et une ligne `persistance` par minute, après 5 min de mesures |

**Pourquoi la balise en dernier ?**
- Sans broker, `client.connect()` échoue et le programme s'arrête.
- Sans récepteur abonné, les messages sont perdus (Mosquitto ne les garde pas).

Attendre **2 à 3 minutes** que le capteur d'air chauffe avant de faire une démonstration.

### Arrêter le projet

**Stop** dans Thonny, `Ctrl + C` dans le terminal du récepteur, puis `docker compose stop`.
L'historique reste dans PostgreSQL ; les nouvelles mesures s'ajoutent à la suite.
⚠️ Ne pas utiliser `docker compose down -v` : le `-v` **efface la base de données**.

**Balise autonome (sans PC)** : dans Thonny, *Fichier → Enregistrer sous → Appareil MicroPython*
→ `main.py`. Elle démarre seule dès qu'elle est alimentée. Ensuite, toujours cliquer sur **Stop**
avant de lancer un autre programme.

### Mode économie d'énergie (deep sleep) — `balise_veille.py`

Préparation du passage sur batterie. Entre deux mesures, la carte se met en **deep sleep** :
le processeur et le Wi-Fi sont coupés, et au réveil **la carte redémarre à zéro**
(le fichier `main.py` est relancé depuis le début, toutes les variables sont perdues).

**Un cycle (une mesure par minute)**

| # | Étape | Détail |
|---|---|---|
| 0 | Sortie de secours | **Seulement après un vrai démarrage** (mise sous tension, RESET), pas après un réveil de deep sleep : LED **bleue 3 s** ; si le bouton **BOOT** est appuyé, pas de sommeil, la main est rendue à Thonny |
| 1 | Cause du démarrage | `machine.reset_cause()` : réveil de deep sleep, mise sous tension, autre (elle décide aussi de l'étape 0) |
| 2 | Jamais d'attente infinie | chaque étape qui attend a un délai maximum : DHT11 3 essais, Wi-Fi 10 s, **broker MQTT 5 s** (`client.connect(timeout=5)`) |
| 3 | Mesurer **avant** le Wi-Fi | DHT11 (3 essais espacés de 2 s), air = moyenne de 10 lectures |
| 4 | État et cause | mêmes règles que `balise.py` ; la LED prend la couleur de l'état et reste allumée pendant le Wi-Fi et MQTT (pas d'attente en plus) |
| 5 | Wi-Fi | 10 s maximum, sinon on se rendort |
| 6 | MQTT | connexion (5 s maximum, sinon erreur), publication du même JSON sur `balise/mesures`, déconnexion |
| 7 | Erreurs | toute erreur (DHT, Wi-Fi, MQTT) est affichée, puis on se rendort : jamais de blocage |
| 8 | Dormir | LED éteinte (même après une erreur), Wi-Fi coupé, puis `machine.deepsleep()` pour le reste de la minute |

La durée de la partie active est affichée à chaque cycle (`Partie active : … s`) pour le calcul de la consommation.
Pour la réduire, la LED bleue de 3 s n'apparaît pas aux réveils, et la LED d'état n'ajoute pas d'attente :
on gagne environ 5 s par cycle (estimation : environ 7-10 s avant, environ 2-5 s après, à mesurer sur la carte).

Le programme n'a **pas de boucle** : il s'exécute une seule fois, de haut en bas, puis s'endort.
C'est le réveil qui le relance (la carte redémarre à zéro et exécute `main.py` depuis la première ligne).

Une fois `main.py` sur la carte, **Thonny n'est plus nécessaire** : il doit même être **fermé**, car en se
connectant il envoie un Ctrl+C qui arrête le programme (la LED reste alors bleue et rien n'est envoyé).
Le câble USB ne sert plus qu'à alimenter la carte ; les mesures passent par le Wi-Fi.

**Résultat du test (02/12, 23:19 → 23:41, Thonny fermé)** : 23 mesures en 22 minutes, une toutes les
**60,0 à 60,4 s** (les 0,2 s en plus = le redémarrage de la carte, avant `debut`). Un seul cycle raté sur 22
(23:27, Wi-Fi ou broker trop lent) : la carte ne s'est pas bloquée, elle s'est rendormie et a repris au cycle suivant.

**Installer** : enregistrer le fichier sur la carte sous le nom **`main.py`**
(*Fichier → Enregistrer sous → Appareil MicroPython*), puis appuyer sur **RESET**.
Le programme **doit** s'appeler `main.py` : c'est lui que la carte relance à chaque réveil
(lancé avec ▶ depuis Thonny, il ne fait qu'un cycle, puis au réveil la carte lance l'ancien `main.py`).

**Reprendre la main avec Thonny** (la carte est branchée sur le port « USB », l'USB natif de l'ESP32-C6 :
pendant le deep sleep la connexion disparaît, Thonny affiche une déconnexion) :
1. Appuyer **une fois** sur **RESET** → la LED devient bleue (attendre un réveil ne suffit pas :
   après un réveil de deep sleep, il n'y a pas de LED bleue).
2. **Pendant les 3 s de LED bleue**, maintenir **BOOT** → `Bouton BOOT appuyé : pas de sommeil`.
3. Dans Thonny, cliquer sur **Stop** pour se reconnecter, puis supprimer ou renommer `main.py` sur la carte.

Après un deep sleep, le port COM ne revient **pas toujours tout seul** (Thonny : `could not open port`,
ou le port n'apparaît plus) : appuyer sur **RESET**, ou débrancher et rebrancher le câble.

⚠️ Ne pas maintenir BOOT **en appuyant sur RESET** : ça met la carte en mode de téléchargement du firmware.
**Stop** dans Thonny pendant la partie active arrête aussi le programme avant le sommeil
(mais la partie active ne dure que quelques secondes : le bouton BOOT est plus pratique).

**Pourquoi un délai MQTT plutôt qu'un chien de garde (WDT)** : `umqtt` n'a pas de délai par défaut,
donc sans précaution `client.connect()` peut rester bloqué si le PC ne répond pas. On lui donne un délai
de 5 s : c'est plus simple qu'un chien de garde, et un WDT ne peut plus être arrêté une fois lancé
(il aurait redémarré la carte 30 s après un Stop dans Thonny). Limite : seuls les blocages prévus
(capteur, Wi-Fi, broker) sont couverts, pas un blocage imprévu ailleurs dans le programme.

**Revenir au mode continu** : reprendre la main (ci-dessus), puis enregistrer `balise.py` sur la carte
sous le nom `main.py` (ou supprimer `main.py` et lancer `balise.py` avec ▶).

**Pourquoi le capteur d'air limite le gain** : son élément chauffant reste alimenté en permanence
(on ne le coupe pas, sinon il lui faudrait 2-3 minutes de chauffe à chaque réveil). Il consomme environ
**35 mA en continu** (3,3 V ÷ 95 Ω ≈ 35 mA, soit environ 0,115 W), même pendant le deep sleep.
Le deep sleep économise le processeur et surtout le Wi-Fi, mais pas ce chauffage.

**Protocole de mesure prévu** (testeur USB entre l'alimentation et la carte) :
1. Remettre à zéro le compteur de mAh du testeur.
2. **1 h en mode continu** (`balise.py`) → noter les mAh consommés.
3. Remettre à zéro, puis **1 h en deep sleep** (`balise_veille.py` en `main.py`) → noter les mAh.
4. Courant moyen (mA) = mAh consommés en 1 h.
5. **Autonomie (h) = capacité de la batterie (mAh) × 0,8 ÷ courant moyen (mA)**
   (le 0,8 garde une marge : on ne vide jamais complètement une batterie et le régulateur a des pertes).

**Côté PC** : rien ne change (`recepteur.py`, Grafana, `prediction.py`). Avec une mesure par minute,
`prediction.py` a toujours au moins 5 minutes de mesures dans sa fenêtre de 10 minutes, et l'alerte
Grafana (qui regarde les 2 dernières minutes) trouve toujours une mesure récente.

---

## 7. Voir les données

### Grafana — le tableau de bord (http://localhost:3000)

- Première connexion : `admin` / `admin`, puis choisir un nouveau mot de passe.
- *Dashboards* → **Balise qualité de l'air** : état, cause, valeurs actuelles, courbes et dernières mesures.
  Il se rafraîchit toutes les 5 s.
- La source de données PostgreSQL et le tableau de bord sont créés automatiquement à partir du dossier `grafana/`.
  Dans Grafana, l'hôte de la base est `postgres:5432` (le nom du service Docker), pas `localhost`.

### Alerte Discord

- Grafana vérifie toutes les 20 secondes la dernière mesure ; si elle est **Poor**, un message est envoyé sur Discord
  **et par e-mail** (« ⚠️ Qualité de l'air : mauvaise », avec la cause et « Pensez à aérer la pièce. »).
- L'e-mail part du compte Gmail `SMTP_USER` vers `ALERT_EMAIL_TO` (réglages dans `.env`).
- Un seul message par épisode : pas de message quand l'air redevient bon, et un rappel seulement
  si l'état reste Poor pendant 24 h.
- Tout est défini dans `grafana/provisioning/alerting/discord.yml` (le texte du message y est écrit une seule fois,
  pour Discord et l'e-mail) ; l'URL du webhook et les identifiants Gmail viennent de `.env`.
- Pour tester : vaporiser du parfum ou de l'alcool **dans la pièce, à 1 ou 2 mètres de la balise**
  (valeur > 1000 → Poor). Ne jamais vaporiser directement sur le capteur : la fiche du MP503 l'interdit.

### Prédiction de l'état dans 10 minutes (`prediction.py`)

Lancer dans un **3ᵉ terminal**, à côté de `recepteur.py` : `python prediction.py`.
Chaque minute, il lit les 10 dernières minutes (moyennes par minute avec `time_bucket`) et enregistre
**deux prévisions** dans la table `predictions` :

| Méthode | Calcul |
|---|---|
| `tendance` | Une droite (régression linéaire, moindres carrés) par mesure — air, température, humidité —, prolongée de 10 minutes |
| `persistance` | La référence : « rien ne change », les valeurs prévues sont celles de la dernière minute |

- Moins de 5 minutes de mesures récentes → pas de prévision.
- Chaque valeur prévue est bornée à ce que les capteurs peuvent mesurer (air 0–4095, humidité 0–100 %,
  température −10 à 50 °C), puis l'état et la cause sont calculés avec **les mêmes règles que `balise.py`**.
- Grafana affiche la méthode `tendance` : panneau **État prévu dans 10 min**, et courbes en pointillés
  placées à l'heure prévue, à côté des courbes réelles.

**Évaluer les prévisions** avec `requetes/mae.sql` (dans pgAdmin, ou
`Get-Content requetes/mae.sql -Raw | docker compose exec -T postgres psql -U balise -d balise` dans PowerShell).
Chaque prévision est comparée à la moyenne réelle de la minute prévue :

| Critère | Signification |
|---|---|
| **MAE** (erreur absolue moyenne) | Écart moyen entre la valeur prévue et la valeur réelle, dans l'unité de la mesure. Plus petit = mieux |
| **État juste** | % de prévisions qui donnent le bon état (Good / Moderate / Poor). Trompeur seul : comme Good est fréquent, dire « toujours Good » obtient déjà un bon score (colonne `toujours_good_pct`) |
| **Rappel** | Parmi les minutes réellement Moderate ou Poor, % qui avaient été prévues non-Good. C'est la capacité à **voir venir** un problème |
| **Fausses alertes** | Nombre de prévisions non-Good alors que l'état réel était Good |

Une méthode n'est utile que si elle fait **mieux que la persistance**.

### pgAdmin — la base de données (http://localhost:5050)

- Connexion : `admin@example.com` + le `PGADMIN_PASSWORD` du fichier `.env`.
- *Register → Server* : hôte **`postgres`**, port `5432`, base `balise`, utilisateur **`balise`**,
  mot de passe = `POSTGRES_PASSWORD` du fichier `.env`.
- Les données : *Databases → balise → Schemas → public → Tables → mesures* → clic droit → *View/Edit Data*.

---

## 8. Problèmes fréquents

| Symptôme | Cause probable / solution |
|---|---|
| Aucun port COM dans Thonny | Câble USB « charge seule » → prendre un câble de données |
| `ETIMEDOUT` / « le capteur de température ne répond pas » | Fil mal enfoncé (souvent le GND) → appuyer sur les fils, relancer |
| La carte s'éteint (LED rouge éteinte) | Court-circuit 3V3 / GND → débrancher et vérifier le câblage |
| `Wi-Fi OK` n'apparaît jamais | Partage éteint, ou pas en 2,4 GHz, ou mauvais nom / mot de passe |
| `ImportError: no module named 'config'` sur la carte | `config.py` n'a pas été copié sur la carte |
| Erreur à `client.connect()` (`ECONNABORTED`, `EHOSTUNREACH`) | Mauvaise IP dans `BROKER`, conteneurs arrêtés, PC pas sur le même réseau, ou pare-feu |
| `ECONNRESET` pendant l'envoi | Message envoyé sans `.encode()` (problème des accents) |
| `docker compose up` : `port is already allocated` | Mosquitto ou PostgreSQL Windows tourne encore → l'arrêter (voir installation, étape 5) |
| `password authentication failed for user "balise"` | Le mot de passe de `.env` a changé après la création de la base (il n'est lu qu'au premier démarrage) |
| Rien n'arrive dans le terminal du récepteur | `balise.py` non lancé, ou conteneurs arrêtés |
| Tableau de bord Grafana figé | `recepteur.py` arrêté |
| `balise_veille.py` : LED **bleue qui reste allumée**, rien n'arrive | Thonny connecté a arrêté le programme → fermer Thonny, appuyer sur RESET |
| `balise_veille.py` : port COM absent après un deep sleep | Normal pendant le sommeil ; s'il ne revient pas → RESET, ou débrancher / rebrancher |

---

## 9. Évolution du projet

- **Version 1** : Mosquitto installé sur Windows, `recepteur.py` écrivait les mesures dans un fichier
  `mesures.csv`, et un tableau de bord **Streamlit** (`dashboard.py`) lisait ce fichier.
  Le code de cette version reste dans l'historique Git (commit `9d1ad54`).
- **Version 2** : tout tourne dans **Docker** (Mosquitto, PostgreSQL, Grafana, pgAdmin).
  `recepteur.py` enregistre dans **PostgreSQL**, et **Grafana** remplace Streamlit.
  Les mots de passe sont sortis du code (`config.py` et `.env`, ignorés par Git).
  **Alerte Discord et e-mail** envoyée par Grafana quand l'état passe à Poor.
  Sécurité : PostgreSQL, Grafana et pgAdmin ne sont accessibles que depuis le PC (`127.0.0.1`) ;
  seul Mosquitto (1883) est ouvert au réseau, pour la carte.
- **TimescaleDB** (demande du professeur) : la table `mesures` devient une hypertable découpée par jour,
  et `date_heure` passe en `TIMESTAMPTZ` (instant exact avec fuseau). Les requêtes Grafana et l'alerte
  filtrent directement sur `date_heure`, ce qui permet de ne lire que les jours utiles.

Les mesures de la version 1 (fichiers CSV) sont gardées en local pour le rapport, mais ne sont pas sur GitHub.

---

## 10. Pour la suite

- **Niveau normal** : batterie + BMS
  (ne jamais brancher une batterie Li-ion/LiPo directement sur la carte sans circuit adapté).
- **Niveau avancé** : prédiction de la qualité de l'air à partir de l'historique de la table `mesures`,
  module RTC, ventilation automatique.
- **À grande échelle** : relier Mosquitto à Apache Kafka pour stocker et traiter les flux de nombreuses balises.

> Ne jamais publier le vrai nom du Wi-Fi ni les mots de passe : ils restent dans `config.py` et `.env`,
> qui sont ignorés par Git.
