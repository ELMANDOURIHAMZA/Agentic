# Calcul du score

Les poids par défaut sont : compétences et certifications obligatoires 40 %,
expérience 20 %, diplôme 15 %, compétences souhaitées 10 %, langues 5 %,
cohérence documentaire 10 %. La configuration vérifie que la somme vaut 100.

Pour les critères sémantiques, `match = 1`, `partiel = 0,5`, `absent = 0`.
Le score d'une catégorie est la moyenne des critères évalués. Le critère
« compétences et certifications obligatoires » calcule une moyenne commune
des compétences obligatoires et des certifications requises : une certification
obligatoire absente diminue donc le même compartiment de 40 %. Les certifications
correspondantes et manquantes sont conservées et affichées séparément.

L'expérience vaut `min(années candidat / années exigées, 1)`. La conformité
documentaire est ramenée sur 100 puis convertie en ratio. Le score final est borné
à 0–100 et arrondi à une décimale.

Une catégorie sans exigence est exclue du dénominateur puis son poids est
redistribué proportionnellement entre les catégories ayant une exigence. Elle
ne vaut donc ni zéro ni 100 par défaut.

Le diplôme est facultatif : lorsque l'offre ne précise aucun diplôme requis,
l'Agent 1 conserve le champ `required_degree` vide et le Matching Agent exclut
le critère `degree` du calcul. Son poids est alors redistribué entre les
critères actifs ; l'absence d'un diplôme exigé ne pénalise donc pas le candidat.

Le score ne décide jamais d'une embauche ou d'un rejet.

## Revue humaine obligatoire

Le poids de 10 % de la cohérence documentaire peut laisser un score élevé à un
dossier incohérent. Sans modifier le score, l'interface signale « Revue humaine
obligatoire » quand la conformité est inférieure à 70/100 ou qu'une incohérence
est de gravité élevée (détail admin, classement, tableau de bord, PDF).

## Contrat de critères du Matching Agent

Le LLM n'évalue que les critères sémantiques. Leur liste exacte est calculée par
`expected_criteria_ids` : `degree` (si un diplôme est exigé),
`required_skill:<x>`, `required_certification:<x>`,
`preferred_skill:<x>`, `language:<x>`. Elle est transmise dans
`<criteres_attendus>`. Une réponse avec un critère manquant, inconnu ou en double
est rejetée (une nouvelle tentative, puis erreur de l'agent) : un critère absent
n'est jamais compté comme un échec. Une preuve qui ne figure pas dans le profil
ramène le verdict à « absent ».

## Barème de conformité documentaire

Les champs d'identité CIN et diplôme sont extraits localement à partir du texte
OCR / texte des pièces. Seuls les faits académiques non identifiants du diplôme
(intitulé, établissement, année) sont transmis au LLM ; le texte de la CIN n'est
jamais transmis à Groq. Les comparaisons nominatives sont déterministes.

Départ à 100 :

| Anomalie | Pénalité |
|---|---|
| Document illisible ou vide | −50 par document |
| Information absente ou non lisible (jamais une fraude) | −10 |
| Prénom ou nom CIN ↔ CV, titulaire du diplôme ↔ candidat : correspondance partielle | −30 |
| Idem, sans correspondance | −50 |
| Intitulé du diplôme ↔ CV : partiel / aucun mot en commun | −10 / −20 |
| Année du diplôme divergente (< 5 ans / ≥ 5 ans) | −20 / −35 |

Le niveau est borné à 0 et utilisé tel quel par le matching. Chaque anomalie porte
un type (`identity`, `diploma_holder`, `diploma_title`, `year`, `institution`,
`missing`, `unreadable`) et une explication.
