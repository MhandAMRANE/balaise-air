-- Comparaison des méthodes de prévision (tendance, persistance, plus tard modele).
-- Chaque prévision est comparée à la moyenne réelle de la minute prévue (date_prevue).
-- Lancer dans pgAdmin, ou :
--   Get-Content requetes/mae.sql -Raw | docker compose exec -T postgres psql -U balise -d balise   (PowerShell)

SELECT p.methode,
       count(*) AS nb_previsions,

       -- Erreur moyenne (MAE) : écart moyen entre prévu et réel, dans l'unité de la mesure
       round(avg(abs(p.air_prevu - r.air))::numeric, 1)                  AS mae_air,
       round(avg(abs(p.temperature_prevue - r.temperature))::numeric, 2) AS mae_temperature,
       round(avg(abs(p.humidite_prevue - r.humidite))::numeric, 2)       AS mae_humidite,

       -- État juste : % de prévisions avec le bon état (Good / Moderate / Poor)
       round(100.0 * avg((p.etat_prevu = r.etat)::int), 1)               AS etat_juste_pct,
       -- Le même % pour une méthode qui dirait toujours « Good »
       round(100.0 * avg((r.etat = 'Good')::int), 1)                     AS toujours_good_pct,

       -- Rappel : parmi les minutes réellement non-Good, combien étaient prévues non-Good
       count(*) FILTER (WHERE r.etat <> 'Good')                          AS non_good_reels,
       count(*) FILTER (WHERE r.etat <> 'Good' AND p.etat_prevu <> 'Good') AS non_good_detectes,
       round(100.0 * count(*) FILTER (WHERE r.etat <> 'Good' AND p.etat_prevu <> 'Good')
             / nullif(count(*) FILTER (WHERE r.etat <> 'Good'), 0), 1)  AS rappel_pct,

       -- Fausses alertes : prévu non-Good alors que le réel était Good
       count(*) FILTER (WHERE r.etat = 'Good' AND p.etat_prevu <> 'Good') AS fausses_alertes

FROM predictions p
JOIN (
    -- Le réel, minute par minute
    SELECT time_bucket('1 minute', date_heure) AS minute,
           avg(temperature) AS temperature, avg(humidite) AS humidite, avg(air) AS air,
           max(etat) AS etat    -- le pire état de la minute (ordre alphabétique Good < Moderate < Poor)
    FROM mesures
    GROUP BY minute
) r ON r.minute = time_bucket('1 minute', p.date_prevue)
-- Pour une période précise, décommenter (pas de fonction sur la colonne : exclusion des chunks) :
-- WHERE p.date_prevue >= '2026-11-23 14:00+01' AND p.date_prevue < '2026-11-23 15:00+01'
GROUP BY p.methode
ORDER BY p.methode;
