# Library and Blu-ray Availability Checker

## Overview

This Scrapy project checks the availability of movies from a provided list in various local library systems and checks for physical media releases (4K, Blu-ray, DVD) on Blu-ray.com.

It takes an Excel file (`movies.xlsx`) as input, and creates a new Excel file with the search results (which libraries have the movies on physical media, including desired editions, along with notes) as output.

Depending on the flags used:
* **Library Search:** It performs a multi-pass search across configured libraries (first using director info, then potentially a second pass without director info for movies not found in priority locations). It aggregates results and applies filtering logic based on desired formats (`best`, `year`) and library priority before saving to an output Excel file (default: `movies_updated.xlsx`).
* **Blu-ray Search:** It checks Blu-ray.com for physical media details (4K, BD count, DVD) based on the movie's title and release year. It saves this metadata, merged with the original input, to a separate Excel file (default: `bluray_run.xlsx` if run alone, otherwise uses the `--output` parameter).

**Intended Workflow:**
The typical intended workflow involves two steps:
1.  Run the Blu-ray search first to gather format availability data.
2.  Manually update your input `movies.xlsx` file (or create a new one) using the Blu-ray results to set the `best` (e.g., 'BD' if Blu-ray exists) and `year` (if you want a specific edition) columns accurately.
3.  Run the Library search using the *updated* input file to find available copies based on your preferences.

**Target Libraries (Configured in `utils.py`):**
* Palo Alto City Library
* Peninsula Library System (Menlo Park)
* Santa Clara County Library District (Los Altos)
* San Francisco Public Library
* Sunnyvale Public Library
* San Jose Public Library
* _(Add others if configured in `utils.py`)_

**Physical Media Check:**
* Blu-ray.com (US region)

## Features

* Reads a movie list from an Excel file.
* **Library Search:**
    * Scrapes multiple library catalogs (Bibliocommons, potentially others like Aspen, Encore, Polaris, Vega if configured).
    * Performs a two-pass search: Pass 1 uses director info; Pass 2 (optional) retries movies not found in priority libraries (without director info).
    * Aggregates results across all selected library spiders.
    * Applies final filtering based on `best`/`year` preferences and priority libraries (`utils.get_priority_libraries()`).
    * Generates informative `notes` based on availability (e.g., year mismatches, DVD availability if BD preferred but not found, streaming info).
* **Blu-ray Search:**
    * Scrapes Blu-ray.com for physical media availability (4K, Blu-ray count, DVD) using title and release year.
    * Merges results with the original input list.
* Uses Selenium with Firefox for scraping websites that heavily rely on JavaScript.
* Handles title variations and parsing (subtitles, articles) via `utils.prepare_title`.
* Configurable settings via `settings.py` (delay, concurrency, etc.).
* Command-line arguments (`run.py`) to control which spiders run, input/output files, and logging verbosity.
* Outputs results to Excel files and generates a detailed log file (`library_search.log`).

## Requirements

* Python 3.7+
* Mozilla Firefox browser installed.
* Python packages (see `requirements.txt` section below).

## Installation

1.  **Clone the repository:**
    ```bash
    git clone <your-repository-url>
    cd <your-repository-directory>
    ```

2.  **Create and activate a virtual environment (recommended):**
    ```bash
    python -m venv venv
    # On Windows
    venv\Scripts\activate
    # On macOS/Linux
    source venv/bin/activate
    ```

3.  **Install required packages:**
    Create a `requirements.txt` file with the following content:
    ```txt
    scrapy
    pandas
    openpyxl
    selenium
    webdriver-manager
    Twisted # Explicitly required by CrawlerRunner logic
    # Add any other specific dependencies if used
    ```
    Then run:
    ```bash
    pip install -r requirements.txt
    ```
    *Note: `webdriver-manager` will automatically download and manage the appropriate GeckoDriver for Selenium and Firefox.*

## Configuration

1.  **Input File (`movies.xlsx`):**
    * Create an Excel file named `movies.xlsx` (or specify a different name via the `-i` argument).
    * It must contain the following columns in the first sheet:
        * `title`: The movie title (Required).
        * `release_year`: The original theatrical release year (Required, used for Blu-ray matching).
        * `director`: Director's name (Used by library spiders in Pass 1).
        * `best`: Preferred format ('BD', 'DVD', 'None'). Crucial for library search filtering. Initially can be 'None', update after Blu-ray run.
        * `year`: Specific edition year you might be looking for (Used by library spiders, use 'None' or leave blank if not applicable).
    * Ensure headers match exactly.

2.  **Scrapy Settings (`settings.py`):**
    * Adjust `DOWNLOAD_DELAY`, `CONCURRENT_REQUESTS_PER_DOMAIN`, `LOG_LEVEL`, default `OUTPUT_FILE` name, etc.
    * Review `ROBOTSTXT_OBEY` (currently `False`).

3.  **Library Configuration (`utils.py`):**
    * `get_library_configs()`: Defines target libraries, URLs, and selectors. Modify if websites change or to add/remove libraries/types. Ensure the `type` matches spider names/flags (e.g., 'bibliocommons', 'aspen_discovery').
    * `get_priority_libraries()`: Defines which libraries trigger the stopping condition for the second library pass.

## Usage (`run.py`)

The script is executed via `python run.py` with various command-line flags.

**Arguments:**

* `-i <file>`, `--input <file>`: Input Excel file (default: `movies.xlsx`).
* `-o <file>`, `--output <file>`: Output Excel file (default: `movies_updated.xlsx` for library runs, `bluray_run.xlsx` for bluray-only runs).
* `-b`, `--bibliocommons`: Run *only* Bibliocommons library spiders.
* `--aspen`, `--encore`, `--polaris`, `--vega`: Run *only* the respective library spiders (if configured in `utils.py`). (Currently hidden in help text).
* `-a`, `--all`: Run *all configured library spiders* (performs Pass 1 & Pass 2 if needed). This does *not* include the Blu-ray.com spider.
* `-d`, `--bluray`: Run the Blu-ray.com spider.
* `-v`, `--verbose`: Enable DEBUG level logging (outputs more detail).

**Important Notes:**

* If **no spider flags** (`-b`, `-a`, `-d`, etc.) are provided, the script defaults to running the **full library search** (equivalent to `-a`).
* It is **strongly recommended to run Blu-ray and Library searches separately** using distinct output files to avoid confusion, matching the "Recommended Workflow" below. Running both in one command (`-a -d`) might lead to the Blu-ray output overwriting the library output if the same default output file is used.

**Examples:**

1.  **Run Blu-ray check only (Recommended First Step):**
    ```bash
    # Uses movies.xlsx, saves to bluray_run.xlsx
    python run.py -d

    # Uses specific input, saves to specified output
    python run.py -d -i my_movie_list.xlsx -o my_bluray_results.xlsx
    ```

2.  **Run All Library checks (Recommended Second Step, after updating input):**
    ```bash
    # Uses updated movies.xlsx, saves to movies_updated.xlsx
    python run.py -a

    # Uses specific updated input, saves to specified output
    python run.py -a -i updated_movies.xlsx -o final_library_results.xlsx
    ```

3.  **Run only Bibliocommons library checks:**
    ```bash
    python run.py -b -i updated_movies.xlsx -o biblio_results.xlsx
    ```

4.  **Run with Verbose Logging:**
    ```bash
    python run.py -a -v -i updated_movies.xlsx
    ```

## Recommended Workflow

1.  **Prepare Initial Input:** Create `movies.xlsx` with at least `title` and `release_year`. `director` is needed for the first library pass. `best` and `year` can initially be 'None' or blank.
2.  **Run Blu-ray Search:**
    ```bash
    python run.py -d -i movies.xlsx -o bluray_results.xlsx
    ```
3.  **Analyze Blu-ray Results:** Open `bluray_results.xlsx`. Check the `status`, `4K_Available`, `BD_Count`, `DVD_Available` columns.
4.  **Update Input for Library Search:** Modify your `movies.xlsx` (or create a copy like `movies_for_library.xlsx`):
    * Set the `best` column: Use 'BD' if `BD_Count` > 0, otherwise leave as 'None' (or potentially 'DVD' if that's desired and `DVD_Available` is 'Yes').
    * Set the `year` column *only if* you need a specific Blu-ray edition year found during your analysis (this triggers stricter matching in the library search). Otherwise, leave it as 'None'.
    * Ensure the `director` column is populated if you want the first library pass to use it.
5.  **Run Library Search:** Use the *updated* input file.
    ```bash
    python run.py -a -i movies_for_library.xlsx -o final_results.xlsx
    ```
6.  **Check Final Results:** Open `final_results.xlsx`. The `libraries` column shows libraries holding the desired format (respecting priority rules), and the `notes` column provides additional context.

## Output

1.  **Excel File(s):**
    * **Blu-ray Run (`-d`):** (Default: `bluray_run.xlsx`, or `-o <file>`) Contains original input columns plus:
        * `status`: Overall result from Blu-ray.com (e.g., "Physical Releases Found", "Not Found", "Error").
        * `4K_Available`: 'Yes' / 'No'.
        * `BD_Count`: Integer count of Blu-ray releases found.
        * `DVD_Available`: 'Yes' / 'No'.
    * **Library Run (`-a`, `-b`, etc.):** (Default: `movies_updated.xlsx`, or `-o <file>`) Contains original input columns plus processed results:
        * `libraries`: Comma-separated list of libraries holding the movie according to the filtering logic (priority, best/year matching).
        * `notes`: Dot-separated strings providing context (e.g., year mismatches, DVD found if BD missing, streaming availability from non-priority sources, possible matches).
        * `possible`: Dot-separated list of potential matches needing verification found during scraping.
        * _(Intermediate columns like `bd_libraries` are removed before final save)._

2.  **Log File:** (Default: `library_search.log`, configurable in `settings.py`)
    * Contains detailed runtime logging. Check this file for errors or unexpected behavior. Use `-v` for maximum detail.

## Project Structure
