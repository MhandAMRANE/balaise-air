CREATE EXTENSION IF NOT EXISTS timescaledb;

CREATE TABLE IF NOT EXISTS mesures (
    id          SERIAL,
    date_heure  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    temperature REAL,
    humidite    REAL,
    air         INTEGER,
    etat        VARCHAR(10),
    cause       VARCHAR(50),
    PRIMARY KEY (id, date_heure)   -- TimescaleDB impose la colonne de temps dans la clé primaire
);

-- create_hypertable crée aussi automatiquement l'index sur date_heure.
SELECT create_hypertable('mesures', by_range('date_heure', INTERVAL '1 day'), if_not_exists => TRUE);

-- Prévisions calculées par prediction.py (état prévu 10 minutes plus tard)
CREATE TABLE IF NOT EXISTS predictions (
    id                 SERIAL,
    date_calcul        TIMESTAMPTZ NOT NULL,   -- quand la prévision a été faite
    date_prevue        TIMESTAMPTZ NOT NULL,   -- le moment prévu (date_calcul + 10 min)
    temperature_prevue REAL,
    humidite_prevue    REAL,
    air_prevu          INTEGER,
    etat_prevu         VARCHAR(10),
    cause_prevue       VARCHAR(50),
    methode            VARCHAR(20) NOT NULL,   -- 'tendance', 'persistance' ou 'modele'
    PRIMARY KEY (id, date_prevue)
);

-- Découpée par jour sur date_prevue : c'est la colonne utilisée pour comparer au réel
SELECT create_hypertable('predictions', by_range('date_prevue', INTERVAL '1 day'), if_not_exists => TRUE);
