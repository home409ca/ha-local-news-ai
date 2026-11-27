# Local News AI

[English](README.md)

Local News AI zbiera wiadomości z RSS i Atom. Korzysta z agenta Google Gemini skonfigurowanego w Home Assistant, aby zamieniać clickbait w samodzielne polskie paski wiadomości i oceniać znaczenie wydarzeń. Domyślny obszar to Podleszany, Mielec, powiat mielecki, Podkarpacie i Polska. Wiadomości światowe mogą trafić na pasek przy ważności od 3/5.

## Instalacja przez HACS

Wymagany jest Home Assistant **2026.10.4 lub nowszy** i działający HACS. Instalacja przez HACS będzie dostępna po udostępnieniu publicznego repozytorium.

1. Otwórz **HACS → ⋮ → Repozytoria niestandardowe**.
2. Wklej URL publicznego repozytorium `ha-local-news-ai`, wybierz typ **Integracja** i dodaj.
3. Otwórz pozycję **Local News AI**, pobierz wydanie i uruchom ponownie Home Assistant.
4. Przejdź do **Ustawienia → Urządzenia i usługi → Dodaj integrację → Local News AI**.

Przed publikacją możesz zainstalować integrację lokalnie. Skopiuj folder `custom_components/local_news_ai` do folderu `custom_components` w katalogu konfiguracji Home Assistant, uruchom system ponownie i wykonaj krok 4.

## Gemini i źródła RSS

1. W integracji **Google Gemini** użyj istniejącego agenta konwersacyjnego lub dodaj agenta w ramach tej samej konfiguracji Gemini.
2. W ustawieniach tego agenta wyłącz **sterowanie Home Assistant**. To odcina dostęp do sterowania urządzeniami również wtedy, gdy materiał RSS zawiera polecenia skierowane do modelu.
3. W Local News AI wybierz tę encję w polu **Agent konwersacyjny Gemini**. Możesz też uruchomić jedynie RSS i wskazać agenta później. Wystarczy klucz skonfigurowany już w oficjalnej integracji.

Aby zarządzać źródłami, wejdź w **Ustawienia → Urządzenia i usługi → Local News AI → Konfiguruj**. W menu możesz dodać, edytować lub usunąć kanał. Podaj adres publicznego RSS lub Atom, nazwę i priorytet od 1 do 5. Edycja obejmuje też przełącznik **Włączony**. Domyślne źródła zweryfikowano 26–27 listopada 2026 r.

| Źródło | Adres kanału | Priorytet |
| --- | --- | --- |
| Hej.Mielec | `https://hej.mielec.pl/pl/rss.xml` | 5 |
| Urząd Miasta Mielca | `https://www.mielec.pl/feed/` | 5 |
| RMF24 | `https://www.rmf24.pl/feed` | 2 |
| TVN24 | `https://tvn24.pl/najnowsze.xml` | 2 |
| RMF24 Świat | `https://www.rmf24.pl/fakty/swiat/feed` | 2 |

W opcjach możesz też dodać zweryfikowany [kanał Rzeczpospolitej](https://www.rp.pl/rss_main). W polu obszaru oddziel miejsca przecinkami, zaczynając od najbliższego.

## Ustawienia i działanie

| Ustawienie | Domyślnie |
| --- | --- |
| Pobieranie RSS | Co 60 min i przy uruchomieniu integracji |
| Cykl Gemini | Co 180 min, niezależnie od RSS |
| Limit AI | 5 kandydatów na cykl, kolejno |
| Wiek artykułu kwalifikujący do AI | Do 48 h |
| Minimalna ważność | 3/5 |
| Historia | 30 dni |
| Fragmenty stron | Wyłączone |

Pierwsza zaplanowana analiza rusza po upływie interwału AI. Akcja ręczna może uruchomić ją wcześniej, jeśli w kolejce są artykuły i od ostatniego cyklu minął wymagany odstęp. Gemini dostaje oryginalny tytuł i treść z kanału (opis, jeśli kanał udostępnia tylko opis) do 2500 znaków łącznie w nowym kontekście. Opcjonalnie integracja czyta do 96 KiB odpowiedzi HTML, gdy opis jest krótki. Kanał ma limit 512 KiB i 75 pozycji na pobranie. Artykuły bez wiarygodnej daty lub informacji do napisania konkretnego nagłówka są pomijane przez AI.

Integracja zapisuje próbę przed wywołaniem Gemini. Timeout, błędna odpowiedź i restart po rozpoczęciu próby nie powodują ponownego wysłania tego artykułu. Niewysłane pozycje mogą przejść do następnego cyklu, jeśli mieszczą się w limicie wieku. Tożsamości zapisów usuniętych z widocznej historii wygasają po maksymalnie 30 dniach. Usunięcie całej integracji kasuje także te identyfikatory.

## Encje i dashboard

| Encja | Znaczenie |
| --- | --- |
| `sensor.local_news_important_count` | Liczba opublikowanych wiadomości w historii |
| `sensor.local_news_latest` | Tytuł najnowszego opublikowanego artykułu i lista do 15 artykułów w atrybucie `articles` |
| `sensor.local_news_critical_count` | Liczba wiadomości o ważności 5 w historii |
| `sensor.local_news_last_update` | Ostatnie udane pobranie, liczba pozycji RSS, do pięciu oryginalnych nagłówków w `rss_items` i błędy kanałów |
| `sensor.local_news_ai_last_analysis` | Czas rozpoczęcia ostatniego cyklu, liczba oczekujących i ostatni błąd analizy |
| `binary_sensor.local_news_critical` | Co najmniej jedna wiadomość o ważności 5 w historii |

Skopiuj zawartość [dashboard_example.yaml](dashboard_example.yaml) do edytora konfiguracji YAML pustego dashboardu lub dodaj obie karty do istniejącego widoku. Używa standardowych kart **Encje** i **Markdown**. Jeśli Twoje identyfikatory encji się różnią, zaktualizuj je w przykładzie.

W Kiosk Satellite z wtyczką **Zdjęcia, pogoda i wiadomości 1.3.0** wpisz `Local News AI` w polu **Źródło paska wiadomości**. Paski pochodzą z atrybutu `headlines` encji `sensor.local_news_important_count`. W ustawieniach ogólnych możesz wybrać **Liczbę nagłówków na pasku** od 1 do 15 (domyślnie 10). Najpierw trafiają tam świeże wiadomości spełniające próg, następnie świeże wiadomości o niższej ważności, w tym regionalne i krajowe. Brakujące miejsca uzupełniają starsze nagłówki z historii, oznaczone datą. Jeśli w historii jest za mało trafnych wyników, pasek pokazuje tyle, ile już przeanalizowano. Domyślne wagi to 70 dla Mielca i regionu, 20 dla Polski i 10 dla świata. Waga 0 wyłącza daną grupę. W edycji kanału można też ustawić maksymalną liczbę pasków z tego źródła (0 oznacza brak limitu). Reklamy i powtórzone nagłówki są pomijane. Ta funkcja dotyczy listy pasków i korzysta z zapisanych wyników, więc nie wywołuje Gemini. Nowy styl stosuje się do kolejnych analiz.

W opcjach źródeł możesz dodać **RMF24 Świat** (`https://www.rmf24.pl/fakty/swiat/feed`). Gdy waga świata jest dodatnia, integracja przeznacza jedną pozycję w partii liczącej co najmniej dwie wiadomości na dostępny artykuł z kanału przeznaczonego dla wydarzeń światowych.

## Akcje i powiadomienia

Przycisk **Analizuj teraz** (`button.local_news_analyze_now`) uruchamia jedną partię bez czekania na odstęp. Obowiązuje ustawiona liczba artykułów na cykl, a wcześniej wysłane pozycje są pomijane.

- `local_news_ai.refresh` pobiera aktywne kanały RSS.
- `local_news_ai.analyze` uruchamia analizę z zachowaniem limitu okresu i liczby artykułów.
- `local_news_ai.list_articles` zwraca w Narzędziach deweloperskich w zakładce **Akcje** wszystkie pozycje RSS zachowane w historii, także oczekujące i pominięte przez AI.
- `local_news_ai.mark_read` przyjmuje pole `article_id` dostępne jako `id` w atrybucie `articles`.
- `local_news_ai.clear_history` usuwa widoczną historię i pozostawia tymczasowe skróty deduplikacyjne przetworzonych pozycji. Akcja wymaga uprawnień administratora.

Skopiuj [automation_example.yaml](automation_example.yaml) do edytora YAML automatyzacji i zamień `notify.mobile_app_replace_me` na własną akcję powiadomienia. Automatyzacja reaguje jednokrotnie na zdarzenie publikacji artykułu o ważności 5. Możesz zmienić `importance` na 4 dla osobnej automatyzacji. Artykuły odtworzone z historii po restarcie nie emitują zdarzenia ponownie.

## Rozwiązywanie problemów i ograniczenia

- **Puste zestawienie**. Sprawdź liczbę pozycji RSS, ustawienia wieku, próg ważności i atrybut `pending_count`. Możesz ręcznie wywołać najpierw `refresh`, potem `analyze`.
- **Błąd agenta**. Sprawdź `analysis_error` przy encji ostatniego cyklu. `agent_unavailable` oznacza brak dostępnej encji agenta. `disable_device_control_for_agent` oznacza, że w agencie trzeba wyłączyć sterowanie HA. `gemini_refused_or_rate_limited` zatrzymuje bieżący cykl, a kolejne oczekujące pozycje przechodzą na następny cykl.
- **Błąd kanału**. Zobacz `rss_errors` przy encji ostatniej aktualizacji. Niektóre portale blokują automatyczny dostęp lub zwracają stronę HTML pod adresem RSS. Działające kanały są przetwarzane niezależnie.
- **Historia niedostępna**. RSS może nadal działać, a analiza czeka na odzyskanie historii z kopii zapasowej i ponowne wczytanie integracji. Przy błędzie zapisu integracja wstrzymuje wysłanie niezatwierdzonej pozycji i pokazuje `history_write_failed`.
- **Deduplikacja** opiera się na GUID w obrębie źródła, adresie URL i podobnych tytułach w oknie 36 h. Różne nagłówki opisujące to samo zdarzenie mogą czasem przejść jako osobne artykuły. Identyfikacja między źródłami jest heurystyczna.
- **Jakość danych**. Streszczenia i kategorie pochodzą z Gemini i zależą od treści źródła. Integracja przechowuje oryginalny tytuł i link. Jedna instancja obsługuje do 20 kanałów pod publicznymi adresami HTTP lub HTTPS.
- **Dane wysyłane do Gemini**. Oficjalny agent otrzymuje wybrany obszar zainteresowania, nagłówek i krótki opis publicznego artykułu.

## Publikacja pierwszego wydania

1. Utwórz publiczne repozytorium GitHub `ha-local-news-ai`. Dodaj krótki opis i tematy `home-assistant`, `hacs` oraz `rss`.
2. W [manifest.json](custom_components/local_news_ai/manifest.json) zamień `OWNER` w adresach dokumentacji i zgłoszeń na właściciela repozytorium. Dodaj rzeczywisty login opiekuna do `codeowners`. Uzupełnij właściciela praw w [LICENSE](LICENSE).
3. Prześlij **zawartość** folderu `ha-local-news-ai` do katalogu głównego repozytorium, łącznie z `.github`. Wersja integracji to już `1.3.0`.
4. W **Releases → Draft a new release** utwórz znacznik i wydanie `v1.3.0`. Tekst zmian znajdziesz w [CHANGELOG.md](CHANGELOG.md). HACS pobiera pliki integracji z wydania, więc osobny plik ZIP do release jest zbędny.
5. Dodaj opublikowany adres do HACS jako repozytorium niestandardowe typu **Integracja** i wykonaj próbę instalacji.

Testy są uruchamiane w GitHub Actions na Linuksie. Lokalnie na Linuksie, z Pythonem 3.14, wykonaj `python -m pip install -r requirements_test.txt`, a potem `python -m pytest`. Testy zastępują odpowiedź Gemini lokalnym wynikiem.

Dokumentacja [Google Gemini](https://www.home-assistant.io/integrations/google_generative_ai_conversation/), [conversation.process](https://www.home-assistant.io/actions/conversation.process/), [repozytoriów niestandardowych HACS](https://www.hacs.xyz/docs/faq/custom_repositories/) i [wymagań publikacji HACS](https://www.hacs.xyz/docs/publish/integration/).
