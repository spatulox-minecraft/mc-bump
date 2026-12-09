# Audit : le template Fabric comme seule référence des versions (mc-bump v3)

Exploration, puis décisions, pour le changement suivant : au lieu de résoudre
nous-mêmes les dépendances Fabric, lire celles du template officiel
(<https://fabricmc.net/develop/template/>). On l'obtient avec le CLI officiel
`@fabricmc/cli`, pris à sa dernière version à chaque run.

Contexte : la PR ExtendedTimePotion#9. Loom 1.18.2 plante sur Minecraft 26.4
(`NumberFormatException: "3-mojang"` dans `LibraryContext.supportsJava19OrLater`).
La table de toolchain n'a pas vu venir le problème, et la liste d'escalade a bougé
fabric-api et loader pour rien.

État audité : `main` au commit `4d05210`, le 2026-12-09. Rien n'a été modifié dans
le code.

---

## 1. Décisions

**Le template Fabric devient la seule référence de ce que Fabric recommande pour
une version de Minecraft. Le template a toujours raison.** On le lit avec
`@fabricmc/cli init`, version la plus récente, téléchargée à chaque run.

| Valeur | Source après le changement | Source aujourd'hui |
|---|---|---|
| `minecraft_version` (la cible) | **inchangée** : manifeste Mojang et `minecraft.channels` | idem |
| `java_version` | **inchangée** : manifeste Mojang de la version demandée | idem |
| `loader_version` (figé, sonde de disponibilité) | `gradle.properties` du template, **même s'il est instable** | meta `/v2/versions/loader/<mc>`, stables seulement |
| `fabric_api_version` (figé, sonde de disponibilité) | `gradle.properties` du template | Modrinth |
| `loom_version` | **la série** lue dans le template (`1.19-SNAPSHOT` → `1.19`), résolue vers la dernière stable de cette série **compatible avec le Java de la version demandée** (`1.19.7`) | table par version de MC (`fabric_toolchain.json`) |
| Wrapper Gradle | **celui du template, seul** (`gradle-wrapper.properties`) | max(table, Gradle déclaré par la Loom) |

Les quatre questions de la première version de cet audit sont tranchées :

| # | Question | Décision |
|---|---|---|
| 1 | Gradle : template seul, ou `max(template, module Loom)` ? | **template seul** |
| 2 | Rétroportages vers d'anciennes versions de MC ? | **on se base sur le Java de la version demandée.** Loom est filtrée par `java_version`, et si aucune Loom de la série recommandée ne tourne dessus, l'échec est explicite (section 3.5). |
| 3 | Nouvelle version majeure de mc-bump ? | **oui, v3** (section 9) |
| 4 | Loader instable pour une cible instable ? | **oui, le template a toujours raison** |

Ce qui ne change pas :
- loader et fabric-api restent **figés**. Une mise à jour ne les écrit pas, seule
  l'escalade les fait monter (`Resolved`, `base.py:28`).
- La toolchain ne monte que si le mod est **en dessous** du template, et ne descend
  jamais (`satisfies()`).
- L'**échelon d'escalade Loom** (section 7) est conservé.

Effet estimé sur `main` : environ **−800 lignes nettes**. Avec cette règle, la
PR #9 aurait eu Loom 1.19.7 et Gradle 9.8.2 dès la mise à jour.

---

## 2. Ce que fait le template (exploration)

### 2.1 Il n'y a rien à « télécharger » : on passe par le CLI

La page `/develop/template/` est une application Svelte. Le projet est **généré
dans le navigateur** (`FabricMC/fabricmc.net`, `scripts/src/lib/template/`), et
aucune URL ne sert un zip. Le même générateur est publié sur npm sous le nom
`@fabricmc/cli` (binaire `fabric`, `0.1.506` publié le 2026-12-08).

- **Un seul fichier.** C'est un `bundled.mjs` construit avec esbuild. Toutes les
  dépendances sont en `devDependencies` et intégrées au fichier, donc `npx`
  n'installe que ce paquet.
- **C'est la commande que Fabric utilise elle-même.** Son workflow
  `deploy-template.yml` génère les branches de `fabric-example-mod` avec :

  ```sh
  node bundled.mjs init -n 'Example Mod' -m modid -p 'com.example' -v <mc> -o splitSources -o mojangMappings
  ```

Les autres sources envisagées sont écartées :

| Source | Pourquoi elle est écartée |
|---|---|
| `fabric versions <mc> --json` | ne donne pas Gradle, il faudrait une deuxième source |
| Branche `<mc>` de `fabric-example-mod` | retard jusqu'au samedi, versions stables seulement. Vérifié : pas de branche `26.4` au 2026-12-09 alors que meta la liste comme stable. |
| Fichiers `.eta` / `gradle-wrapper.properties` du dépôt du site | ne contiennent ni loader ni fabric-api (le générateur les calcule au moment de générer), donc deux références. Ce sont des fichiers source, pas une interface publiée. |

### 2.2 Comment le template choisit chaque valeur

Source : `scripts/src/lib/template/template.ts` (`computeConfig`),
`scripts/src/lib/Api.ts` et `cli/commands/init.ts`.

| clé | règle du template | écart avec mc-bump aujourd'hui |
|---|---|---|
| version de MC acceptée par `-v` | `getTemplateGameVersions()` : toutes les **stables**, plus **la toute dernière** version instable, sinon `fatalError` (section 5, point 2) | mc-bump accepte toute version du manifeste Mojang |
| `loader_version` | `getRecommendedLoaderVersion()` : dernier loader **stable** si la version de MC est stable, sinon `loaderVersions[0]`, **qui peut être instable**. Liste globale, pas par version de MC. | mc-bump : dernier stable listé **pour cette version de MC**. **Décision 4 : on suit le template.** |
| `fabric_api_version` | maven `fabric-api/maven-metadata.xml`, filtré sur la branche (`+26.4`), `.pop()` (le dernier **publié**) | Modrinth, `max(date_published)` |
| `loom_version` | **constante** `1.19-SNAPSHOT`, identique pour toutes les versions de MC | table par version de MC |
| Gradle | **constante** `9.8.2` (`templates/gradle/wrapper/...`), identique pour toutes les versions de MC | max(table, Gradle déclaré par la Loom) |
| Java | table codée en dur | manifeste Mojang. **mc-bump garde le sien** (décision 2). |

Ce qu'il faut retenir : **le template ne donne pas « la toolchain dont Minecraft X a
besoin », mais « la toolchain que Fabric utilise aujourd'hui »**. Pour une mise à
jour vers la dernière version de MC, c'est exactement ce qu'il faut, et c'est ce
qui a manqué pour 26.4.

---

## 3. Comment l'intégrer

### 3.1 Une seule lecture, deux façons d'obtenir le template

`FabricLoader` (dans `lib/loaders/fabric.py`, qui contient déjà tout ce qui est
propre à Fabric) gagne une fonction `_template(minecraft) -> FabricTemplate`
(loader, api, série de Loom, Gradle, version du CLI), mise en cache pour le run.
Elle fonctionne de deux façons :

1. **Si `MCBUMP_FABRIC_TEMPLATE=<dossier>` est défini (en CI)** : on lit un template
   déjà généré par un job isolé (section 3.2). Python n'exécute aucun code tiers.
2. **Sinon (CLI local `mc-bump.py`)** :
   - `npm view @fabricmc/cli version` donne la dernière version `X` ;
   - `npx --yes @fabricmc/cli@X init -y -n mcbump -m mcbump -p com.example -v <mc> <tmp>`
     génère le template ;
   - on lit `<tmp>/gradle.properties` et `<tmp>/gradle/wrapper/gradle-wrapper.properties`.

   On demande d'abord la version `X`, puis on exécute exactement `@X` : la version
   affichée dans la PR est garantie d'être celle qui a produit les valeurs. Sans
   Node, l'échec est explicite : « Node ≥ 22 est requis pour lire le template
   Fabric ».

`resolve()` et `resolve_one()` (escalade `--bump-api` / `--bump-loader`) lisent
tous les deux `_template()`. Le seam `Loader` ne change pas, et NeoForge n'est pas
concerné.

### 3.2 En CI : un job isolé, sans token

Le job `update-and-test` a `contents: write`, `pull-requests: write` et
`issues: write`, et `actions/checkout` laisse le token dans `.git/config`. Le CLI
est la dernière version publiée sur npm, pas épinglée : s'il était compromis, il
s'exécuterait avec ces droits. Lancer `npx` dans une étape du même job ne suffit
pas non plus : le code pourrait modifier le runner (`.mc-bump/`, `~/.gitconfig`,
hooks) pour les étapes suivantes.

D'où un job séparé, `fabric-template`, avant `update-and-test` :

```yaml
fabric-template:
  permissions:
    contents: read                      # read-only, enough for a private mod
  steps:
    - uses: actions/checkout@v7
      with: { persist-credentials: false }   # no token left on disk
    - uses: actions/checkout@v7          # mc-bump, to compute the target
      with: { repository: spatulox-minecraft/mc-bump, ref: ..., path: .mc-bump, persist-credentials: false }
    - run: python3 .mc-bump/scripts/mc-bump.py --print-target   # Mojang manifest + channels
    - uses: actions/setup-node@v5
      with: { node-version: 22 }
    - run: |
        V="$(npm view @fabricmc/cli version)"
        npx --yes "@fabricmc/cli@$V" init -y -n mcbump -m mcbump -p com.example -v "$MC" template
        echo "$V" > template/.cli-version
    - uses: actions/upload-artifact@v7   # only the two properties files and .cli-version
update-and-test:
  needs: fabric-template
  # download the artifact, then MCBUMP_FABRIC_TEMPLATE=<dir> for mc-bump.py
```

- Le job ne s'exécute que si `loader: fabric`.
- **`--print-target`** est un nouveau flag : il calcule la cible sans rien écrire.
  Aujourd'hui, ce calcul est noyé dans le flux d'update (`mc-bump.py:268`).
- **L'artefact** ne contient que les deux fichiers `.properties` et la version du
  CLI. Le job principal ne lit que ces trois fichiers.
- `contents: read` reste dans les permissions qu'accorde l'appelant du workflow
  réutilisable. Les mods n'ont rien à changer de ce côté.

### 3.3 Lecture stricte

Le CLI est en `0.x`, publié en continu (506 versions), sans garantie de
compatibilité. On ne devine rien :
- **Une clé absente ou illisible** (`loader_version`, `fabric_api_version`,
  `loom_version`, `distributionUrl`) fait échouer le run : « le template Fabric a
  changé de format (CLI X) ».
- **On vérifie que le template correspond à la cible.** Le `minecraft_version` du
  template doit être la cible demandée, sinon c'est un échec.
- **Une Loom qui n'est pas en `<série>-SNAPSHOT` ni une version exacte** est un
  échec.

### 3.4 « Pas encore supporté » ou « erreur »

Aujourd'hui, `resolve()` renvoie `Resolved.usable == False` quand Fabric n'est pas
prêt. Ça donne le statut `unsupported` et le code de sortie 2, considérés comme
normaux. Avec le CLI, il faut tenir la même distinction :

| Sortie du CLI | Statut mc-bump |
|---|---|
| `The minecraft version <mc> does not exist.` (pas encore dans meta, ou instable mais pas la dernière) | `unsupported` (2) |
| `Could not find a valid Fabric API version for Minecraft <mc>` | `unsupported` (2) |
| tout autre échec (réseau, npm, Node absent, format inconnu) | erreur (1) |

Comparer des messages d'erreur est fragile. Si l'un d'eux change, on retombe sur
« erreur » : c'est un échec bruyant, jamais une fausse réussite.

### 3.5 Loom et Gradle à partir du template

Loom (décision 2 : le Java de la version demandée fait foi) :

1. **Série** : `buildtool_line("1.19-SNAPSHOT") → "1.19"` (`toolchain.py:315`).
2. **Faut-il monter ?** `satisfies(current, "1.19")`. Si le mod y est déjà, Loom ne
   bouge pas.
3. **Version exacte** : la plus récente des versions stables de la série
   (`_stable_looms()` et `in_line()`) dont le Java déclaré
   (`org.gradle.jvm.version` dans son `.module`) est **≤ `java_version`** de la
   version demandée. C'est exactement le filtre de `_newest_in_line()`
   (`toolchain.py:231`). `STABLE_LOOM` refuse toujours d'écrire un SNAPSHOT.
4. **Aucune version de la série ne tourne sur ce Java** : échec explicite.

   > Fabric recommande fabric-loom 1.19, qui demande Java 25. Minecraft 1.20.1 est
   > livré avec Java 17. Épinglez une Loom compatible avec `--loom VERSION`.

   C'est le cas d'un rétroportage vers une ancienne version. L'auto-update vise
   toujours la dernière version, il n'est pas concerné.

Ces appels au maven de Fabric ne sont pas une référence de plus : le template a
décidé de la série, on ne fait que fixer la version exacte et vérifier qu'elle
démarre.

Gradle (décision 1 : template seul) :
- On prend le Gradle du template (`9.8.2`), seulement s'il est **plus récent** que
  le wrapper du mod. On ne descend jamais.
- On l'écrit avec `wrapper_for()` et `published_checksum()` (inchangés).
- Avec `--loom` (épinglé à la main), le wrapper n'est pas touché : la personne qui
  épingle choisit aussi son Gradle.

---

## 4. Ce qui se simplifie (sur `main`, ligne v3)

| Élément | Lignes | Devient |
|---|---|---|
| `lib/loaders/fabric_toolchain.json` | 177 | supprimé de `main` (reste sur `release/v1` et `release/v2`) |
| `scripts/refresh-toolchain.py` | 149 | supprimé de `main` (idem) |
| `.github/workflows/internal-toolchain.yml` | 104 | **conservé, mais ne rafraîchit plus que `release/v1` et `release/v2`** (section 9.3) |
| `lib/toolchain.py` : table, `required_for`, `introducing_commits`, lecture de l'example mod, `plan_toolchain` | 328 | environ 50 (`version_numbers`, `satisfies`, `in_line`, `_newest_in_line` avec son filtre Java) |
| `FabricLoader._toolchain`, `_loom_requirements`, cache `_table` | ~40 | environ 10 |
| `FabricLoader._read_loom_module` | ~30 | environ 20 : **Java seulement** (décision 2). La partie Gradle disparaît (décision 1). |
| `FabricLoader._loader_for`, `_latest_fabric_api`, `MODRINTH_FABRIC_API` | ~40 | lecture de `_template()` |
| `tests/test_toolchain.py` | 341 | environ 70 |
| **Ajouts** : `_template()` avec ses deux modes et la lecture stricte, `--print-target`, job `fabric-template`, tests de lecture | — | environ +200 |
| Wiki : *Versions-and-compatibility § The toolchain*, *CLI § refresh-toolchain*, *Troubleshooting* (2 entrées), règle de tag dans *Getting-Started* | — | une section « Ce que Fabric recommande » |

Ce qui disparaît, au-delà des lignes :
- **La logique fragile de la table.** `introducing_commits()` doit deviner commit
  généré contre commit fait main, à cause de la régénération des anciennes branches
  par Fabric en 2026. Le repli « version listée juste en dessous » de
  `required_for()` est la cause directe de la PR #9.
- **Le déplacement hebdomadaire de `@v3`.** La ligne v3 n'a plus de table à
  rafraîchir : son tag ne bouge que pour une vraie release.
- **Modrinth** comme source réseau.

---

## 5. Ce qui ne sera plus disponible

1. **Une toolchain historique par version de MC.** Le template donne la toolchain
   d'aujourd'hui, quelle que soit la version. Pour un rétroportage, mc-bump ne sait
   plus quelle Loom utilisait Fabric pour 1.20.1 : il filtre la série recommandée
   par le Java de la version demandée, et échoue clairement si rien ne convient
   (section 3.5). Il faut alors `--loom`.
2. **Cibler une version instable qui n'est pas la plus récente.** C'est un choix de
   Fabric dans `getTemplateGameVersions()` :

   ```ts
   if (!v.stable) {
       // Hide unstable versions, other than the latest snapshot.
       return versions[0].version == version;
   }
   ```

   Le CLI accepte **toutes les stables**, plus l'entrée en tête de Fabric meta
   **si elle est instable** :

   | Tête de la liste meta | Accepté | Refusé |
   |---|---|---|
   | `26.4` (stable), au 2026-12-09 | toutes les stables | `26.4-rc-2`, `26.4-pre-3`… |
   | `26.5-snapshot-1` | les stables et `26.5-snapshot-1` | `26.4-rc-2` et les instables plus anciennes |
   | `26.5-rc-1` | les stables et `26.5-rc-1` | `26.5-pre-3`, `26.5-snapshot-x`… |

   L'auto-update vise la version la plus récente des canaux du mod, qui est en
   général justement la dernière parue. Ça ne coince que dans deux cas :
   - **`--minecraft-version` sur une instable ancienne** ;
   - **des canaux qui sautent la plus récente**, par exemple `[release, pre]` quand
     une `rc` sort avant que le mod soit passé à la dernière `pre`.

   Les deux donnent le statut `unsupported`.
3. **Un loader garanti stable** pour une cible instable. Le template peut donner un
   loader instable pour une snapshot ou une RC. Accepté (décision 4).
4. **La vérification « loader publié pour cette version précise »**
   (`/v2/versions/loader/<mc>`). Le template prend la liste globale. Sans effet en
   pratique, puisque Fabric Loader ne dépend pas de la version de MC.
5. **Le Gradle minimum exact de la Loom choisie.** On prend celui du template
   (décision 1). Si Fabric monte sa Loom sans monter son wrapper, le build échoue :
   Gradle refuse le plugin, avec un message qui donne la version demandée. Risque
   accepté, puisque le template a toujours raison.
6. **Le mode hors-ligne pour la toolchain.** La table était embarquée. Désormais,
   il faut le réseau, npm et Node.
7. **Le CLI local sans Node.** `mc-bump.py` sur une machine de développement exige
   Node ≥ 22 (les runners GitHub l'ont déjà).

---

## 6. Risques et parades

| Risque | Gravité | Parade |
|---|---|---|
| CLI compromis sur npm (dernière version, pas épinglée) | moyenne | job `fabric-template` séparé, `contents: read`, `persist-credentials: false`. Seuls deux fichiers `.properties` en sortent (section 3.2). |
| CLI qui change de comportement (`0.x`, sans semver) | moyenne | lecture stricte, échec explicite, version du CLI affichée dans la PR et dans le résumé du run (section 3.3) |
| Messages d'erreur du CLI modifiés | faible | on retombe sur « erreur » (bruyant), jamais sur une fausse réussite (section 3.4) |
| Le template est en retard sur un correctif Loom | moyenne | l'échelon d'escalade Loom (section 7) |
| Le wrapper du template est trop vieux pour sa propre Loom | faible | build rouge avec un message Gradle clair. Accepté (décision 1). |
| `.pop()` sur maven-metadata pour fabric-api | faible | c'est le choix de Fabric. mc-bump l'accepte comme référence. |
| Temps de CI : un job de plus, plus `npx` | faible | quelques dizaines de secondes, une fois par semaine |

---

## 7. L'escalade Loom, conservée

Le template peut lui aussi être en retard : Fabric publie un correctif Loom avant de
monter la constante du CLI. L'échelon Loom reste donc utile :

- **Déclenchement** : seulement sur un échec de **build** dont la cause racine
  (dernier `Caused by:`) a pour première ligne `at net.fabricmc.loom.`. La règle est
  dans `fabric.py` (`buildtool_failure(log)`), avec un nouveau résultat
  `BUILDTOOL_FAILED` dans `matrix.py`.
- **Action** : avant fabric-api et loader, prendre la dernière Loom stable, toutes
  séries confondues, compatible avec le Java de la version demandée (même filtre
  qu'en 3.5). Gradle : celui du template, s'il est plus récent que le wrapper. Puis
  relancer toute la matrice.
- **S'il y a encore une erreur Loom** : on s'arrête sans toucher à fabric-api ni au
  loader (« Loom ne supporte pas encore Minecraft X »).
- **S'il n'y a pas d'erreur Loom** : la liste d'escalade reste celle d'aujourd'hui.

Cet échelon n'enlève rien à une configuration de mod et ne change rien quand il n'y
a pas d'erreur Loom. Il peut donc sortir **en v2, avant la séparation des
branches**, et en profiter aux mods restés en v2 (section 9.4).

---

## 8. La PR #9 avec ce changement

| | Loom écrite | Gradle écrit | Build 26.4 | Escalade fabric-api/loader inutile |
|---|---|---|---|---|
| Aujourd'hui (v2) | 1.18.2 (« unchanged, 26.3 needs 1.17 ») | 9.7.1 | ❌ `NumberFormatException` | oui, 3 passes de matrice |
| v2 avec l'échelon Loom | 1.18.2, puis **1.19.7** par l'échelon | 9.7.1, puis Gradle déclaré par 1.19.7 (9.8.0, faute de template en v2) | ✅ attendu après l'échelon | non |
| v3 (template) | **1.19.7** (série `1.19` du template, Java 25 = Java de 26.4) | **9.8.2** | ✅ attendu (le correctif FabricMC/fabric-loom#1683 n'existe que dans la série 1.19) | non |

---

## 9. Passage en v3

### 9.1 Pourquoi c'est une v3

`doc/contributing.md` réserve la v3 aux changements qui cassent la configuration
`.github/mc-bump.yml` d'un mod. Ici, **aucune clé de configuration ne change**,
mais le comportement oui, et les mods épinglent `@v2` précisément pour que leur
CI ne change pas un lundi matin :

| Changement visible pour un mod | v2 | v3 |
|---|---|---|
| Choix de Loom et Gradle | la toolchain historique de la version de MC (table) | la toolchain d'aujourd'hui de Fabric (template) |
| loader / fabric-api disponibles | meta et Modrinth, loader stable seulement | template, loader instable possible pour une cible instable |
| `--minecraft-version` sur une instable ancienne | possible | `unsupported` |
| CLI local `mc-bump.py` | Python seulement | Python **et Node ≥ 22** |
| Jobs de `auto-update.yml` | 1 | 2 (`fabric-template` puis `update-and-test`) |
| `scripts/refresh-toolchain.py` | présent | supprimé |

### 9.2 Ce qu'il faut toucher

- **Branches et tags :**
  - créer `release/v2` à partir du tag `v2` (comme `release/v1` existe déjà) ;
  - `main` devient la ligne v3 ;
  - poser le tag `v3` une fois le self-test vert.
- **`mc-bump-ref` par défaut → `v3`** dans `ci.yml`, `auto-update.yml` et
  `release.yml`. C'est déjà écrit dans `doc/contributing.md` : un appelant sur
  `@v3` avec `v2` par défaut exécuterait les scripts v2.
- **Les références `@v2`** dans `README.md`, `scripts/README.md`, `wiki/Home.md`,
  `wiki/Getting-Started.md`, `wiki/Pipelines.md` (y compris les tableaux
  `mc-bump-ref`) et `wiki/CLI.md` (« The default branch is the v2 line »).
- **`wiki/Migrating.md`** : une section « From v2 to v3 », sur le modèle de
  « From v1 to v2 » (*In short*, *Steps*, *What behaves differently*, *Going back
  to v2*), avec le tableau de la section 9.1. Pas de nouvelle clé de configuration
  à documenter.
- **`doc/contributing.md` § Releasing** : trois lignes (v3 sur `main`, v2 sur
  `release/v2`, v1 sur `release/v1`), et la phrase sur la table de toolchain mise
  à jour (section 9.3).

### 9.3 La table ne disparaît pas tout de suite

`internal-toolchain.yml` rafraîchit aujourd'hui la table de **`main` → `v2`** et de
**`release/v1` → `v1`**, chaque lundi. Un workflow planifié ne tourne que depuis la
branche par défaut : le fichier doit donc **rester sur `main`**, même si `main` n'a
plus de table.

Sa matrice devient :

```yaml
matrix:
  include:
    - branch: release/v2
      tag: v2
    - branch: release/v1
      tag: v1
```

Sans ça, les mods restés en `@v2` ou `@v1` ne verraient plus jamais de nouvelle
version de MC dans leur table : ils retomberaient sur la version listée juste en
dessous, c'est-à-dire le bug de la PR #9 à chaque nouvelle version. Le jour où v1
et v2 ne sont plus maintenues, le workflow est supprimé.

### 9.4 Ordre de mise en œuvre

1. **L'échelon Loom (section 7), sur `main`, publié en v2.** Il corrige la PR #9
   même avec la table actuelle et ne casse aucune configuration.
2. **Créer `release/v2`** à partir de ce `v2`, et passer `internal-toolchain.yml`
   sur `release/v2` et `release/v1`.
3. **Sur `main` : `_template()`, `--print-target` et le job `fabric-template`.**
   On branche loader et fabric-api dessus et on vérifie sur `testmod/` que les
   valeurs concordent avec celles de v2 pour une version stable.
4. **Basculer la toolchain sur le template** (section 3.5), puis supprimer la table,
   `refresh-toolchain.py` et la documentation associée.
5. **Documentation v3** (section 9.2), `mc-bump-ref` à `v3`, tag `v3`.
