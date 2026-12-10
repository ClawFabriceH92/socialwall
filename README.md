# SocialWall

Un mur local de réseaux sociaux en colonnes : chaque réseau s'ouvre dans un vrai moteur Chromium,
en vue mobile, avec sa propre session persistante. Tu te connectes une fois par réseau, et tu ne
reconnectes que quand le site expire la session.

## Pourquoi pas une simple page web

Les réseaux interdisent l'affichage en iframe (`X-Frame-Options: sameorigin` chez LinkedIn,
`DENY` chez Instagram et Facebook, `frame-ancestors` restreint chez WhatsApp). Il faut donc un
moteur navigateur complet, un par colonne. C'est ce que fait Rambox, et c'est ce que fait ce script
en plus léger.

## Installation

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
# Debian/Ubuntu : bibliothèques système de QtWebEngine
sudo apt install libxcb-cursor0 libasound2t64   # libasound2 sur Debian 12 et avant
```

## Lancer

```bash
./run.sh
```

Premier lancement : les colonnes affichent les pages de connexion. Connecte-toi dans chacune.
Les cookies sont enregistrés dans `profiles/<réseau>/` (répertoire en 0700, à exclure des
sauvegardes et des synchronisations cloud) et survivent à la fermeture.

## Version Windows (.exe)

Téléchargement : https://github.com/ClawFabriceH92/socialwall/releases/latest

Dézipper `SocialWall-Windows.zip`, puis lancer `SocialWall.exe`. L'exécutable est accompagné d'un
dossier `_internal` : il doit rester à côté, c'est le moteur Chromium et Qt. C'est une contrainte de
QtWebEngine, un exécutable unique extrairait 200 Mo à chaque lancement.

Au premier démarrage, Windows SmartScreen peut afficher un avertissement : l'exécutable n'est pas
signé. « Informations complémentaires » puis « Exécuter quand même ».

`config.json` et le dossier `profiles/` (sessions) sont créés à côté du `.exe`.

Reconstruire : pousser un tag `vX.Y.Z` identique à `VERSION` dans `socialwall.py` (le workflow
échoue si les deux diffèrent), `build-windows.yml` produit l'exe, vérifie son SHA256 et l'attache
à la release.

## Mise à jour automatique

Au démarrage, l'application interroge la dernière release GitHub. Si une version plus récente existe,
un bandeau apparaît en haut : « Version vX.Y.Z disponible » avec le bouton **Mettre à jour**.

Le téléchargement se fait dans un dossier temporaire et l'archive est vérifiée contre le
`SHA256SUMS.txt` publié avec la release ; si l'empreinte manque ou ne correspond pas, rien n'est
installé. Puis le bouton devient **Redémarrer** :
l'application se ferme, un script détaché remplace les fichiers, et l'application se relance.
`config.json` et `profiles/` sont conservés, aucune reconnexion à refaire.

Vérification manuelle à tout moment : bouton **Mises à jour (vX.Y.Z)** dans la barre d'outils.

Hors Windows, la mise à jour automatique n'installe rien : elle signale la nouvelle version et laisse
faire un `git pull` dans le dépôt. Par ailleurs `run.sh` refuse de démarrer en root, car Chromium
devrait alors tourner sans sandbox sur des pages distantes ; seul `--selftest` (CI sans écran)
accepte ce mode.

## Raccourcis

- `Ctrl+R` : recharger toutes les colonnes
- `Ctrl++` / `Ctrl+-` : zoom global
- Le point coloré de chaque en-tête indique l'état : gris au repos, orange en chargement, vert chargé, rouge en échec.

## Configurer les colonnes

Tout est dans `config.json` (créé au premier lancement à partir de `config.example.json`) :

```json
{
  "column_width": 400,
  "zoom": 0.9,
  "services": [
    {"name": "LinkedIn", "url": "https://www.linkedin.com/messaging/", "ua": "mobile", "on": true},
    {"name": "Slack", "url": "https://app.slack.com/client", "ua": "desktop", "on": true}
  ]
}
```

- `ua` : `"mobile"` ou `"desktop"`. WhatsApp Web et Slack refusent ou cassent en vue mobile, ils
  utilisent `"desktop"`.
- `on` : `false` pour masquer une colonne sans la supprimer.
- `column_width` : largeur d'une colonne en pixels. 400 tient trois colonnes sur un écran 1440.
- `allowed_hosts` (optionnel) : domaines supplémentaires vers lesquels la colonne peut naviguer.
  Par défaut la colonne n'accepte que le domaine de `url` ; les autres navigations partent vers le
  navigateur système. Les services connus (Gmail, Slack, X…) héritent des domaines d'authentification
  nécessaires à leur connexion.

## Ajouter un réseau

Ajoute une entrée dans `services` avec son URL de messagerie et relance. Rien d'autre à faire :
le profil et le dossier de session sont créés automatiquement.

## Limites connues

- Les sessions expirent : quand une colonne affiche la page de connexion, reconnecte-toi dedans.
- Certains sites détectent l'automatisation et peuvent demander une vérification. L'usage est ici
  manuel et normal, ce n'est pas du scraping.
- Pas de compteur de non-lus agrégé en v1 : le mur montre les pages réelles. Un badge par colonne
  demanderait d'injecter du JavaScript dans chaque page, fragile à chaque refonte du site.

## Test sans écran

```bash
xvfb-run -s "-screen 0 1440x980x24" .venv/bin/python socialwall.py --selftest --seconds 12 --out capture.png
```
