<p align="center"><img src="docs/screenshots/dash-fr.jpg" alt="Tableau de bord de VanoAtlas" width="900"></p>

# VanoAtlas

Une application simple pour organiser son travail, sur son propre ordinateur : projets, tâches, réunions, routine quotidienne, planification et notes.

[English version](README.md)

## Installation

**macOS et Linux** (Terminal) :

```bash
curl -fsSL https://raw.githubusercontent.com/yassine-aitmohamed/VanoAtlas-App/main/install.sh | bash
```

**Windows** (PowerShell) :

```powershell
irm https://raw.githubusercontent.com/yassine-aitmohamed/VanoAtlas-App/main/install.ps1 | iex
```

L'application est téléchargée dans `VanoAtlas-App`, dans votre dossier personnel. Un raccourci est créé sur le Bureau et la page http://localhost:8780 s'ouvre. Il faut seulement Python 3. Sous Windows, l'installateur l'ajoute s'il manque.

Vous pouvez aussi télécharger le dépôt en zip, puis ouvrir `install.sh` (macOS, Linux) ou `install.bat` (Windows).

## Contenu

- **Tâches** : tableau avec priorités, échéances, durées estimées et sous-tâches.
- **Projets** : avancement, tâches et jalons.
- **Réunions** : calendrier par mois et par semaine.
- **Tâches quotidiennes** et **planificateur** : glisser les tâches dans la journée, autour des réunions.
- **Chronologie** : projets, jalons et échéances.
- **Notes** : texte et LaTeX, liens `[[entre notes]]`, aperçu PDF.
- **Boîte de réception** : noter une idée en une ligne, la trier plus tard.
- **Statistiques**, matrice des priorités, minuteur de concentration, 15 thèmes, français et anglais.

Les captures montrent des données inventées.

## Vos données

Tout reste dans un seul dossier, `~/.vanoatlas-app`. Il n'y a ni compte ni pistage, et seul votre ordinateur peut ouvrir l'application.

VanoAtlas va sur internet pour quatre choses : les polices et l'affichage des formules, les citations du tableau de bord (Wikiquote et ZenQuotes, une fois par semaine), la synchronisation Google ou iCloud si vous la connectez, et la sauvegarde sur Google Drive si vous la demandez.

Pour ouvrir l'application depuis un téléphone sur le même Wi-Fi, lancez-la avec `VANOATLAS_LAN=1`. Toute personne sur ce réseau peut alors l'ouvrir : à utiliser seulement chez soi.

## Licence

[MIT](LICENSE)
