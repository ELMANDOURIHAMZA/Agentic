# Sécurité, limites et tests

## Mesures en place

Les mots de passe sont hachés avec Argon2. Les sessions sont signées, limitées
dans le temps, révocables à la déconnexion et protégées par CSRF. Les routes
appliquent des contrôles de rôle et les pages candidat ne révèlent pas les
rapports complets ni les incohérences détaillées.

Les pièces téléversées sont contrôlées par extension, MIME, signature binaire
et taille, puis stockées sous un nom UUID dans `UPLOAD_DIR`. Les nouveaux
fichiers sont chiffrés avec Fernet avant écriture disque. Ils sont déchiffrés
uniquement en mémoire pour l'OCR, l'extraction et le téléchargement autorisé.
Les références en base de données restent inchangées lors de la conversion des
anciens fichiers.

La clé `DOCUMENT_ENCRYPTION_KEY` doit être créée localement et sauvegardée
dans un gestionnaire de secrets ou un coffre sécurisé. Elle ne doit jamais
être versionnée. Perdre ou changer cette clé sans ré-encryptage contrôlé rend
les fichiers chiffrés illisibles. Pour créer la clé :
`python -m app.cli generate-encryption-key`.
Après l'avoir ajoutée à `.env`, convertir les anciens fichiers :
`python -m app.cli encrypt-existing-documents`.

Avant les appels à Groq, une redaction locale heuristique enlève les coordonnées,
les identités connues et les lignes personnelles étiquetées du CV et du diplôme.
Les lignes CV portant le sexe/genre, l'âge, la nationalité, l'état civil ou une
référence à une photo sont également supprimées avant l'extraction LLM.
Le texte de la CIN n'est jamais envoyé à Groq : les champs identitaires de la
CIN et du titulaire du diplôme sont extraits localement, puis comparés par code.
Seuls l'intitulé, l'établissement et l'année du diplôme sont transmis à l'agent 3.
Le profil envoyé au matching ne contient ni nom, ni prénom, ni date de naissance.

**Limite importante :** la redaction est heuristique, pas une garantie mathématique
d'anonymisation. Des CV ou diplômes libres peuvent contenir des renseignements
identifiants non reconnus par les motifs. Le mini-projet doit utiliser uniquement
les documents fictifs ; une mise en production demanderait une revue spécialisée
de la chaîne de confidentialité.

## Limites opérationnelles

La limitation des tentatives de connexion est en mémoire. Les emails ne sont pas
relancés automatiquement après un crash. Les tâches de fond FastAPI ne forment
pas une file durable ; les runs interrompus sont récupérés en erreur relançable.
L'OCR et l'extraction locale de l'identité dépendent de la qualité du document et
des libellés détectables.

## Plan de test

Les tests couvrent les routes et rôles, CSRF, XSS, validation des fichiers,
isolation candidat/admin, agents avec transport LLM simulé, contrôle des données
envoyées aux agents LLM, chiffrement/déchiffrement, compatibilité des anciens
fichiers, migrations upgrade/downgrade/upgrade, seed idempotent, lint et format.
Les appels réels à Groq restent opt-in et doivent être exécutés uniquement avec
les documents fictifs et une clé configurée.
