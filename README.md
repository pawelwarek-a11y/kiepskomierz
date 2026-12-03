# Kiepskomierz (PWA)

Aplikacja webowa (PWA) na telefon do oceniania wszystkich odcinków serialu **Świat według Kiepskich** (skala `1,00–10,00`, cytaty, ranking, statystyki sezonów, losowanie i automatyczna synchronizacja dostępności na YouTube kanału Polsat).

## Jak uruchomić (krok po kroku — bez instalowania Pythona!)

1. **Utwórz repozytorium na GitHubie** (np. o nazwie `kiepskomierz`, publiczne — darmowe GitHub Pages wymaga publicznego repozytorium).
2. **Wgraj całą zawartość tego folderu** do repozytorium (z zachowaniem folderów `scripts/` oraz `.github/workflows/`).
3. **Włącz GitHub Pages:**
   - Wejdź w **Settings → Pages**.
   - W sekcji *Build and deployment* wybierz **Source: Deploy from a branch**, gałąź **main**, folder **/ (root)** i kliknij **Save**.
4. **Pobierz pełną bazę odcinków z Wikipedii (1 kliknięcie):**
   - Wejdź w zakładkę **Actions**.
   - Kliknij **Pobierz bazę odcinków z Wikipedii → Run workflow**.
   - Po ok. 20 sekundach plik `episodes.json` sam zaktualizuje się o wszystkie ~589 odcinków z Wikipedii.
5. **Zainstaluj na telefonie:**
   - Otwórz link swojej strony (`https://TWOJ_LOGIN.github.io/kiepskomierz/`).
   - W menu przeglądarki wybierz **Dodaj do ekranu głównego / Zainstaluj aplikację**.

## Automatyczna synchronizacja z YouTube Polsat (opcjonalnie, za darmo)

1. Wejdź do [Google Cloud Console](https://console.cloud.google.com/), utwórz nowy projekt i włącz **YouTube Data API v3**.
2. W zakładce **Credentials (Dane logowania)** wygeneruj **API Key**.
3. W repozytorium na GitHubie wejdź w **Settings → Secrets and variables → Actions → New repository secret**:
   - Nazwa: `YOUTUBE_API_KEY`
   - Wartość: Twój klucz API.
4. *(Opcjonalnie)* Jeśli chcesz skanować konkretną playlistę Polsatu z odcinkami Kiepskich (szybciej i dokładniej), dodaj w **Variables** zmienną `YOUTUBE_PLAYLIST_ID` z ID playlisty (ciąg znaków po `list=` z linku YouTube).
5. Wejdź w **Actions → Synchronizuj dostępność na YouTube Polsat → Run workflow** na pierwszy test. Od tego momentu automat będzie uruchamiał się sam codziennie rano.
