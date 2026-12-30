-- Resolve both clocks before evaluating conflicts. Never join all document pairs.
WITH supported AS (
    SELECT a.id, a.subject, a.predicate, a.scope, a.target, a.value,
           count(DISTINCT o.id) FILTER (WHERE e.stance = 'supports') AS observations,
           count(DISTINCT o.origin) FILTER (WHERE e.stance = 'supports') AS origins,
           max(e.stance = 'opposes') AS opposed
    FROM assertion a JOIN evidence e ON e.claim = a.id
    JOIN observation o ON o.id = e.observation
    WHERE a.valid_from <= :valid_at AND (a.valid_to IS NULL OR :valid_at < a.valid_to)
      AND e.linked_at <= :as_of AND o.available_at <= :as_of
      AND o.timestamp_inferred = 0
      AND a.method <> 'inferred'
      AND (SELECT d.verdict FROM decision d
           WHERE d.claim = a.id AND d.known_at <= :as_of
           ORDER BY d.known_at DESC LIMIT 1) = 'accept'
    GROUP BY a.id
    HAVING observations > 0
), slots AS (
    SELECT subject, predicate, scope,
           count(DISTINCT target) + count(DISTINCT value) AS alternatives,
           max(opposed) AS challenged
    FROM supported GROUP BY subject, predicate, scope
)
SELECT id, observations, origins,
       CASE WHEN alternatives > 1 OR challenged THEN 'disputed' ELSE 'accepted' END AS status
FROM supported JOIN slots USING (subject, predicate, scope)
ORDER BY id;
