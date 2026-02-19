import scrapy
import json
import re
import pandas as pd
from itemadapter import ItemAdapter # Still useful for logging final item
# Make sure utils are correctly imported relative to this file's location
from library_search.spiders.base_spider import BaseLibrarySpider
from library_search.utils import prepare_title, extract_author_lastname, get_library_configs
from library_search.items import MovieItem
# Logging already configured in run.py, but good practice to get logger here too
import logging
logger = logging.getLogger(__name__)


class BiblioCommonsSpider(BaseLibrarySpider):
    """
    Spider for searching BiblioCommons library websites.
    Yields separate items for each qualifying library match.
    Requires pipeline changes for aggregation.
    """
    name = 'bibliocommons'

    def __init__(self, *args, **kwargs):
        super(BiblioCommonsSpider, self).__init__(*args, **kwargs)
        # Load only BiblioCommons library configurations
        self.library_configs = [
            config for config in get_library_configs()
            if config['type'] == 'bibliocommons'
        ]
        if not self.library_configs:
            logger.error("No BiblioCommons libraries configured!")

    # Override start_requests to loop through movies AND libraries
    def start_requests(self):
        """
        Load movies and yield initial search request for each movie at each library.
        """
        try:
            # movies_df should be loaded by BaseLibrarySpider's __init__ or here
            # Assuming self.input_file is set correctly
            self.movies_df = pd.read_excel(self.input_file)
            logger.info(f"Loaded {len(self.movies_df)} movies from {self.input_file}")
        except Exception as e:
            logger.error(f"Failed to load movie data from {self.input_file}: {e}", exc_info=True)
            return # Stop if we can't load input

        if not self.library_configs:
            logger.error("No BiblioCommons libraries configured, cannot yield requests.")
            return

        # For each movie in the input file
        for index, row in self.movies_df.iterrows():
            try:
                movie_data = dict(row) # Original input data
                title = str(movie_data['title'])
                director = movie_data['director']

                # Handle NaN/None for 'best'
                best_raw = movie_data.get('best', None)
                initial_best = 'None' if (pd.isna(best_raw) or best_raw is None) else str(best_raw)

                # Get and validate edition year (target for specific BD checks)
                raw_year = movie_data.get('year', '')
                edition_year_str = ''
                try:
                    # Check if valid (not NaN/None/Empty)
                    if pd.notna(raw_year) and str(raw_year).strip():
                        # Convert float (2012.0) -> int (2012) -> str ("2012")
                        edition_year_str = str(int(float(raw_year)))
                except Exception:
                    # Fallback to simple string conversion if conversion fails
                    edition_year_str = str(raw_year).strip()
                # Validate it looks like a year
                effective_edition_year = edition_year_str if (edition_year_str.isdigit() and len(edition_year_str) == 4) else None

                # Get and validate release_year (used for general item info)
                release_year_str = str(movie_data.get('release_year', ''))
                effective_release_year = release_year_str if (release_year_str.isdigit() and len(release_year_str) == 4) else 'None'

                # Prepare titles/names needed for searching and matching
                director_lastname = extract_author_lastname(director)
                logger.debug(f"CALCULATED director_lastname for '{director}': '{director_lastname}'")
                # Get lowercased versions for matching from prepare_title
                url_title, real_title, _, _, _, _ = prepare_title(title)

                # --- Yield a separate initial request for EACH library ---
                for library_config in self.library_configs:
                    # Construct query using title and director's last name
                    query = f"{url_title} {director_lastname}"
                    # Construct the search URL for the library
                    url = f"{library_config['url']}/v2/search?query=({query})&searchType=keyword&f_FORMAT={library_config['search_url']['add']}"

                    logger.debug(f"Yielding initial search for '{title}' at {library_config['name']}")

                    # Prepare metadata to pass along with the request
                    request_meta = {
                        # Pass original movie data for item creation later
                        'movie': movie_data,
                        'movie_index': index, # Keep index if needed for pipeline logic
                        'library_config': library_config, # Specific library for this request
                        # Pass processed data needed for matching/checks
                        'real_title': real_title, # Lowercased title
                        'director_lastname': director_lastname,
                        'initial_best': initial_best, # User preference
                        'edition_year': effective_edition_year, # Target edition year (or None)
                        'release_year': effective_release_year, # Movie release_year
                        'search_again': False, # Initial search attempt flag
                        # Pass director context flag assuming Pass 1 runs with director
                        'director_search_context': True
                    }
                    # Yield the Scrapy request
                    yield scrapy.Request(
                        url=url,
                        callback=self.parse_search_results,
                        meta=request_meta,
                        errback=self.handle_error
                    )
            except KeyError as e:
                logger.error(f"Input file missing column header: {e}. Skipping row index {index}.")
            except Exception as e:
                logger.error(f"Error preparing requests for row index {index}, title '{row.get('title', 'N/A')}': {e}", exc_info=True)


    def parse_search_results(self, response):
        """Parse search results page for a single library."""
        meta = response.meta
        library_config = meta['library_config']
        movie = meta['movie'] # Original movie data
        search_again = meta.get('search_again', False)

        logger.debug(f"Parsing search results from {library_config['name']} for '{movie['title']}'")

        # Check for no results using the configured selector
        no_results_selector = f"div.{library_config['no_results'].get('class', 'cp-empty-search-result')}"
        no_results = response.css(no_results_selector)
        if no_results:
            logger.info(f"No results found in {library_config['name']} for '{movie['title']}' (Director: {meta.get('director_lastname', 'N/A')})")
            # If this was the first search (with director), try again without director
            if not search_again:
                logger.debug(f"Attempting search again without director for '{movie['title']}' at {library_config['name']}")
                url_title, _, _, _, _, _ = prepare_title(movie['title'])
                # Construct new URL without director lastname
                url = f"{library_config['url']}/v2/search?query=({url_title.replace('/','%2F')})&searchType=keyword&f_FORMAT={library_config['search_url']['add']}"
                # Create new meta, copy necessary fields, set search_again=True and director_search_context=False
                new_meta = meta.copy()
                new_meta['search_again'] = True
                new_meta['director_search_context'] = False # Indicate this search is without director
                yield scrapy.Request(url=url, callback=self.parse_search_results, meta=new_meta, errback=self.handle_error)
            # If search_again was already true, or no results even without director, do nothing further.
            return

        # Process search results if items are found
        item_selector = f"{library_config['item']['element']}.{library_config['item']['class']}"
        items = response.css(item_selector)
        logger.info(f"Found {len(items)} items in {library_config['name']} for '{movie['title']}' using selector '{item_selector}'")

        if not items:
            logger.debug(f"No item elements matched selector for '{movie['title']}' in {library_config['name']}")
            return # No items found on page

        # Extract format information for all items on the page first
        formats = {} # Build formats for items on *this* page only
        for i, item in enumerate(items):
            formats[i] = self.extract_format_info(item, library_config)

        # Yield requests for detail pages of each item
        items_yielded = 0
        for i, item in enumerate(items):
            logger.debug(f"Processing search result item {i} for '{movie['title']}' at {library_config['name']}.")

            # Extract title and subtitle from the search result item
            item_title_raw = item.css(f"span.{library_config['title_class']}::text").get()
            if item_title_raw is None or item_title_raw is Ellipsis: item_title = ""
            else: item_title = str(item_title_raw).replace('[', '').replace(']', '').strip().lower()

            item_subtitle_elem_raw = item.css('span.cp-subtitle::text').get()
            if item_subtitle_elem_raw is None or item_subtitle_elem_raw is Ellipsis: item_subtitle = None
            else: item_subtitle = str(item_subtitle_elem_raw).replace('[', '').replace(']', '').strip().lower()

            # Extract the link (href) to the detail page
            href_selector = f"a[data-key='{library_config['link']['value']}']::attr(href)"
            href = item.css(href_selector).get()

            if not href:
                logger.debug(f"Href is None for item {i}, continuing to next item.")
                continue

            # Construct the full URL for the detail page
            detail_url = f"{library_config['url']}{href}"
            format_str = formats.get(i, "Unknown format") # Get specific format string for this item
            logger.debug(f"Extracted format_data for item {i}: {format_str}")

            # Yield request for THIS specific detail page
            logger.debug(f"Yielding request for item {i} to parse_details: {detail_url}")
            detail_meta = meta.copy() # Start with meta from search request
            # Update meta with information specific to this item
            detail_meta.update({
                'item_title': item_title,
                'item_subtitle': item_subtitle,
                'format_str': format_str # Pass the specific format string
            })
            logger.debug(f"Meta being passed to parse_details for item {i}: {detail_meta!r}") # Log meta

            yield scrapy.Request(
                url=detail_url,
                callback=self.parse_details,
                meta=detail_meta, # Pass tailored meta
                errback=self.handle_error
                )
            items_yielded += 1

        logger.debug(f"Finished processing search result items for '{movie['title']}' at {library_config['name']}")

# WORKING VERSION - Extracts year from display-info-primary span correctly
# Replace your extract_format_info method with this:

    def extract_format_info(self, item, library_config):
        """Extract format information from search result item."""
        formats = []
        # Select each distinct format/manifestation block within the search result item
        copies = item.css('div.manifestation-item.cp-manifestation-list-item.row')
        logger.debug(f"Found {len(copies)} manifestation blocks (copies) within the search item.")

        for i, copy in enumerate(copies):
            # Extract ALL text from display-info-primary span (including text after HTML comments)
            # Use getall() to get all text nodes, then join them
            format_text_parts = copy.css('span.display-info-primary::text').getall()
            
            if format_text_parts:
                # Join all parts and clean up
                full_text = ''.join(format_text_parts).strip()
                logger.debug(f"Manifestation {i+1}: Full text from display-info-primary: '{full_text}'")
                
                # Parse the format and year
                # Format is typically: "Blu-ray Disc, 2012" or "DVD, 1999" or "Streaming Video, 1930"
                # or just "DVD" with no year
                if ',' in full_text:
                    format_part, year_part = full_text.split(',', 1)
                    format_text = format_part.strip()
                    year_text = year_part.strip()
                    logger.debug(f"Manifestation {i+1}: Parsed format='{format_text}', year='{year_text}'")
                else:
                    format_text = full_text.strip()
                    year_text = "no year"
                    logger.debug(f"Manifestation {i+1}: No comma found, format='{format_text}', year='no year'")
                
                # Construct the format entry string (add year specifically for Blu-ray)
                if 'Blu-ray Disc' in format_text or 'Blu-ray' in format_text:
                    format_entry = f"Blu-ray Disc {year_text}"
                else:
                    format_entry = format_text
                
                formats.append(format_entry)
                logger.debug(f"Manifestation {i+1}: Format entry = '{format_entry}'")
            else:
                logger.debug(f"Manifestation {i+1}: Could not find format text")

        if formats:
            # Join unique formats found, sorted alphabetically
            unique_formats = sorted(list(set(formats)))
            result = ', '.join(unique_formats)
            logger.debug(f"Consolidated formats found for item: '{result}'")
            return result
        else:
            logger.warning("Could not extract any format information for this search result item.")
            return "Unknown format"

    def parse_details(self, response):
        """
        Parse ONE library item detail page. Yields a MovieItem if a qualifying
        match is found (definite or maybe).
        Logic adjusted to replicate post_netflix 'maybe' conditions when director not found.
        """
        meta = response.meta
        movie = meta['movie'] # Original movie data
        library_config = meta['library_config']
        library_name = library_config['name']
        # Info specific to the item link that led here:
        item_title = meta['item_title'] # Already lowercase
        item_subtitle = meta['item_subtitle'] # Already lowercase or None
        format_str = meta['format_str'] # Format found on search page for this item
        # User preferences / context from original input:
        initial_best_preference = meta['initial_best']
        target_edition_year = meta['edition_year']
        release_year = meta['release_year'] # For populating final item
        # Get all title variations from utils.prepare_title
        url_title, real_title, short_title, main_title, short_main_title, subtitle = prepare_title(movie['title'])
        director_lastname = meta['director_lastname'] # Already lowercase from meta

        # Determine if this is a "no director" search context
        is_internal_retry = meta.get('search_again', False) # Spider's internal retry flag
        # Check context flag passed from run.py (default to True if missing, assumes director search)
        is_pass1_context = meta.get('director_search_context', True)
        # Context is "no director" if it's an internal retry OR if it's explicitly Pass 2 (not Pass 1 context)
        is_no_director_context = is_internal_retry or (not is_pass1_context)

        logger.debug(f"--- Entering parse_details for Library: {library_name} ---")
        logger.debug(f"URL: {response.url}")
        logger.debug(f"Original Movie Input: {movie!r}")
        logger.debug(f"Item Title (from search): {item_title!r}")
        logger.debug(f"Item Subtitle (from search): {item_subtitle!r}")
        logger.debug(f"Format String (from search): {format_str!r}")
        logger.debug(f"Initial Best Preference: {initial_best_preference!r}")
        logger.debug(f"Target Edition Year: {target_edition_year!r}")
        logger.debug(f"Prepared Titles: real_title={real_title!r}, short_title={short_title!r}, main_title={main_title!r}, short_main_title={short_main_title!r}, subtitle={subtitle!r}")
        logger.debug(f"Director Lastname: {director_lastname!r}")
        logger.debug(f"Is No-Director Context: {is_no_director_context} (Internal Retry: {is_internal_retry}, Pass1 Context: {is_pass1_context})") # Log the context

        script_data = response.css('script[type="application/json"]::text').get()
        if not script_data:
            logger.warning(f"No JSON data found for URL {response.url} in {library_name}")
            return # Stop processing this detail page

        try:
            logger.debug("Attempting to parse JSON data...")
            data = json.loads(script_data)
            logger.debug(f"Parsed JSON Data")

            # Extract metadata ID from URL to find correct entry in JSON
            url_parts = response.url.split('/')
            metadata_id = url_parts[-1] if url_parts else None
            if not metadata_id or 'entities' not in data or 'catalogBibs' not in data['entities'] or metadata_id not in data['entities']['catalogBibs']:
                logger.warning(f"Invalid JSON structure or missing metadata_id for URL {response.url}")
                return # Stop processing this detail page

            # Get item data and fields from JSON
            item_data = data['entities']['catalogBibs'][metadata_id]
            fields = item_data.get('fields', [])

            # Initialize lists to store extracted details
            details = []
            details_alternate_primary = [] # List to hold "Title (" prefixes
            contributors = []
            contains = []
            contains_alternate_primary = [] # List to hold "Title (" prefixes

            # Iterate through JSON fields to extract DETAILS, CONTRIBUTORS, CONTAINS
            for field in fields:
                category = field.get('category', '')
                # Extract DETAILS category (various title fields)
                if category == 'DETAILS':
                    for item in field.get('items', []):
                        field_name = item.get('fieldName', '')
                        # Check against known title-related field names
                        if field_name in ("TITLE", "TITLE_VARIANT", "TITLE_TRANSLATED", "PREFERRED_TITLE", "TITLE_WORK", "VARIANT TITLE"):
                            for entry in item.get('fieldValues', []):
                                primary = entry.get('primary', {}).get('values', [''])[0]
                                secondary_obj = entry.get('secondary')
                                secondary_val = []
                                if secondary_obj and hasattr(secondary_obj, 'get'):
                                    secondary_val = secondary_obj.get('values', [])
                                secondary = " ".join(secondary_val) if secondary_val else None
                                # Ensure primary/secondary are strings and lowercase
                                primary_str = str(primary).lower() if primary is not None else ""
                                secondary_str = str(secondary).lower() if secondary is not None else ""
                                details.append({'primary': primary_str, 'secondary': secondary_str})
                                # Generate alternate primary prefix if parenthesis exists
                                if primary_str and '(' in primary_str:
                                    alt_primary = primary_str.split('(', 1)[0].strip() # Split only once
                                    details_alternate_primary.append(f"{alt_primary} (") # Keep space
                # Extract CONTRIBUTORS category
                elif category == 'CONTRIBUTORS':
                    contributors = field.get('items', []) # Get the list of contributor items
                # Extract CONTAINS category
                elif category == 'CONTAINS':
                    for item in field.get('items', []):
                        for value in item.get('fieldValues', []):
                            if value is None or not hasattr(value, 'get'): continue
                            # Filter based on contentLabel (usually 'Container of' or None for contained works)
                            if value.get('contentLabel') in (None, "Container of"):
                                primary_values = value.get('primary', {}).get('values', [])
                                secondary_obj = value.get('secondary')
                                secondary_val = []
                                if secondary_obj and hasattr(secondary_obj, 'get'):
                                    secondary_val = secondary_obj.get('values', [])
                                secondary = " ".join(secondary_val) if secondary_val else None
                                # Ensure primary/secondary are strings and lowercase
                                secondary_str = str(secondary).lower() if secondary is not None else ""
                                for primary_value in primary_values:
                                    primary_str = str(primary_value).lower() if primary_value is not None else ""
                                    contains.append({'primary': primary_str,'secondary': secondary_str})
                                    # Generate alternate primary prefix if parenthesis exists
                                    if primary_str and '(' in primary_str:
                                        alt_primary = primary_str.split('(', 1)[0].strip() # Split only once
                                        contains_alternate_primary.append(f"{alt_primary} (") # Keep space

            logger.debug(f"Extracted Details for library '{library_name}': {details!r}")
            logger.debug(f"Extracted Contributors for library '{library_name}': {contributors!r}")
            logger.debug(f"Extracted Contains for library '{library_name}': {contains!r}")
            logger.debug(f"Details Alternate Primary Prefixes for library '{library_name}': {details_alternate_primary!r}")
            logger.debug(f"Contains Alternate Primary Prefixes for library '{library_name}': {contains_alternate_primary!r}")

            # --- Perform Matching Logic ---
            add_it = False      # Flag for definite matches
            maybe_match = False # Flag for 'maybe' conditions

            # Convert contributors list structure to string for easier searching
            contributors_str = json.dumps(contributors).lower() # Convert list of dicts to JSON string and lowercase
            # Check if director_lastname is valid and present in contributors
            director_found = bool(contributors and director_lastname and director_lastname.lower() in contributors_str)

            logger.debug(f"Director Found Check: director_lastname='{director_lastname}', contributors_str='{contributors_str[:500]}...', director_found={director_found}")

            # ==============================================================
            # === SECTION 1: Logic when Director IS Found in Record      ===
            # ==============================================================
            if director_found:
                logger.debug(f"--- Checking Matching Cases (Director Found) ---")

                # Condition 1: Clearest case. Search title is same as item title (with no item subtitle).
                if item_subtitle is None:
                    logger.debug(f"  Condition 1 PreCheck: item_subtitle is None (True)")
                    if real_title == item_title or short_title == item_title:
                        add_it = True
                        logger.debug(f"  Match found for library '{library_name}' via Condition 1: Title match, no item subtitle.")
                else: # item_subtitle is not None
                    logger.debug(f"  Condition 1 PreCheck: item_subtitle is not None ('{item_subtitle}')")
                    # Condition 2: If item has subtitle, check full title regex match.
                    try:
                        if isinstance(item_title, str) and isinstance(item_subtitle, str):
                            regex_pattern = f"^{re.escape(item_title)}(?:[:\\,])\\s*{re.escape(item_subtitle)}$" # Escape special chars
                            logger.debug(f"  Condition 2 Check: Regex='{regex_pattern}' vs Title='{real_title}'")
                            if re.fullmatch(regex_pattern, real_title):
                                add_it = True
                                logger.debug(f"  Match found for library '{library_name}' via Condition 2: Full title/subtitle regex match.")
                        else:
                             logger.debug(f"  Condition 2 Check: Skipped regex - item_title or item_subtitle not strings.")
                    except Exception as e:
                        unsure_note = f"Regex error in Condition 2 for {library_name} item '{item_title}': {e}"
                        logger.error(unsure_note)
                        # post_netflix added to unsure on error, replicate by setting maybe_match
                        maybe_match = True
                        logger.debug(f"  Potential match found for library '{library_name}' via Condition 2 Error (Maybe).")

                # Condition 3: If search title has subtitle, match main_title and check search subtitle in item_subtitle.
                if not add_it and main_title != real_title and subtitle and item_subtitle: # Check search subtitle exists
                    logger.debug(f"  Condition 3 Check: main_title != real_title (True), subtitle='{subtitle}', item_subtitle='{item_subtitle}'")
                    title_match_cond3 = (main_title == item_title or short_main_title == item_title)
                    subtitle_match_cond3 = (subtitle in item_subtitle)
                    logger.debug(f"    Title Match: (main='{main_title}' or short='{short_main_title}') == item='{item_title}' -> {title_match_cond3}")
                    logger.debug(f"    Subtitle Match: search_sub='{subtitle}' in item_sub='{item_subtitle}' -> {subtitle_match_cond3}")
                    if title_match_cond3 and subtitle_match_cond3:
                        add_it = True
                        logger.debug(f"  Match found for library '{library_name}' via Condition 3: Main title match & search subtitle in item subtitle.")

                # Check Details (Conditions 4 & 5)
                if details and not add_it:
                    logger.debug(f"  Checking Conditions 4 & 5 (Details)...")
                    for i, detail_entry in enumerate(details):
                        primary = detail_entry.get('primary', '') # Already lowercased
                        secondary = detail_entry.get('secondary', '') # Already lowercased

                        # Condition 4 (Details): Search title matches primary or alternate primary in Details.
                        cond4_exact = (real_title == primary or short_title == primary)
                        cond4_alt = any(alt_primary.startswith(f"{real_title} (") or alt_primary.startswith(f"{short_title} (") for alt_primary in details_alternate_primary)
                        logger.debug(f"    Details[{i}] Cond 4 Check: primary='{primary}'. Exact -> {cond4_exact}. Alt -> {cond4_alt}")
                        if cond4_exact or cond4_alt:
                            add_it = True
                            logger.debug(f"    Match found for library '{library_name}' via Condition 4 (Details - Title Match)")
                            break # Found match in details, exit loop

                        # Condition 5 (Details): Search title has subtitle, main matches primary, subtitle matches secondary/primary.
                        if not add_it and main_title != real_title and subtitle:
                            cond5_main_match = (main_title in primary or short_main_title in primary)
                            cond5_sub_match = (subtitle in secondary or subtitle in primary)
                            logger.debug(f"    Details[{i}] Cond 5 Check: main='{main_title}'/short='{short_main_title}', sub='{subtitle}'. Main Match -> {cond5_main_match}. Sub Match -> {cond5_sub_match}")
                            if cond5_main_match and cond5_sub_match:
                                add_it = True
                                logger.debug(f"    Match found for library '{library_name}' via Condition 5 (Details - Subtitle Match)")
                                break # Found match in details, exit loop
                    if not add_it: logger.debug(f"  No match found in Details.")

                # Check Contains (Conditions 4 & 5 - adapted)
                if contains and not add_it:
                    logger.debug(f"  Checking Conditions 4 & 5 (Contains)...")
                    for i, contain_entry in enumerate(contains):
                        primary = contain_entry.get('primary', '') # Already lowercased
                        secondary = contain_entry.get('secondary', '') # Already lowercased

                        # Condition 4 (Contains): Search title matches primary or alternate primary in Contains.
                        cond4b_exact = (real_title == primary or short_title == primary)
                        cond4b_alt = any(alt_primary.startswith(f"{real_title} (") or alt_primary.startswith(f"{short_title} (") for alt_primary in contains_alternate_primary)
                        logger.debug(f"    Contains[{i}] Cond 4 Check: primary='{primary}'. Exact -> {cond4b_exact}. Alt -> {cond4b_alt}")
                        if cond4b_exact or cond4b_alt:
                            add_it = True
                            logger.debug(f"    Match found for library '{library_name}' via Condition 4 (Contains - Title Match)")
                            break # Found match in contains, exit loop

                        # Condition 5 (Contains): Search title has subtitle, main matches primary, subtitle matches secondary/primary.
                        if not add_it and main_title != real_title and subtitle:
                            cond5b_main_match = (main_title in primary or short_main_title in primary)
                            cond5b_sub_match = (subtitle in secondary or subtitle in primary)
                            logger.debug(f"    Contains[{i}] Cond 5 Check: main='{main_title}'/short='{short_main_title}', sub='{subtitle}'. Main Match -> {cond5b_main_match}. Sub Match -> {cond5b_sub_match}")
                            if cond5b_main_match and cond5b_sub_match:
                                add_it = True
                                logger.debug(f"    Match found for library '{library_name}' via Condition 5 (Contains - Subtitle Match)")
                                break # Found match in contains, exit loop

                        # Maybe condition (Contains): Search title is just *in* the primary contains entry
                        # Only set maybe if not already a definite match AND director was found
                        if not add_it and not maybe_match:
                           if real_title in primary:
                                maybe_match = True
                                logger.debug(f"    Potential match found for library '{library_name}' via Contains - Title contained in primary (Maybe - Director Found Context).")
                                # Don't break here, continue checking other contains entries for a definite match
                    if not add_it: logger.debug(f"  No definite match found in Contains.")

                # Final Check (Maybe): Title matches item title, but item has subtitle (and no definite match found yet).
                # Only set maybe if not already a definite match AND director was found
                if not add_it and not maybe_match and item_subtitle is not None:
                    logger.debug(f"  Final Maybe Check: item_subtitle is not None ('{item_subtitle}')")
                    if real_title == item_title or short_title == item_title:
                        maybe_match = True
                        logger.debug(f"  Potential match found for library '{library_name}' via Final Check: Title matches item title, but item has subtitle (Maybe - Director Found Context).")

                # Catch-all
                if not add_it and not maybe_match:
                    maybe_match = True
                    logger.debug(f"  Director matched but title comparison failed all strict checks for '{library_name}'. Marking as Maybe.")

            # =================================================================
            # === SECTION 2: Logic when Director IS NOT Found in Record     ===
            # === This section replicates post_netflix searchlibraryagain   ===
            # =================================================================
            elif not director_found: # Director *not* found in contributors
                 # Only apply this logic if we are in the "no director" search context
                 # (either second pass from run.py or spider's internal retry)
                if is_no_director_context:
                    logger.debug(f"--- Checking Matching Cases (Director NOT Found - Replicating searchlibraryagain) ---")

                    # Condition 1 (Again): Item has no subtitle, title matches
                    if item_subtitle is None:
                        logger.debug(f"  Again Cond 1: item_subtitle is None (True)")
                        if real_title == item_title or short_title == item_title:
                            maybe_match = True
                            logger.debug(f"    Maybe match found via Again Cond 1: Title match, no item subtitle.")
                    # Condition 2 (Again): Item has subtitle, check regex
                    else:
                        logger.debug(f"  Again Cond 2: item_subtitle is not None ('{item_subtitle}')")
                        try:
                            if isinstance(item_title, str) and isinstance(item_subtitle, str):
                                regex_pattern = f"^{re.escape(item_title)}(?:[:\\,])\\s*{re.escape(item_subtitle)}$"
                                logger.debug(f"    Again Cond 2 Check: Regex='{regex_pattern}' vs Title='{real_title}'")
                                if re.fullmatch(regex_pattern, real_title):
                                    maybe_match = True
                                    logger.debug(f"    Maybe match found via Again Cond 2: Full title/subtitle regex match.")
                            else:
                                logger.debug(f"    Again Cond 2 Check: Skipped regex - item_title or item_subtitle not strings.")
                        except Exception as e:
                             # post_netflix added to unsure on error, replicate maybe_match
                             logger.error(f"Regex error in Again Cond 2 for {library_name} item '{item_title}': {e}")
                             maybe_match = True
                             logger.debug(f"    Maybe match found via Again Cond 2 Error.")

                    # Condition 3 (Again): Search title has subtitle, check main title match & subtitle inclusion
                    if not maybe_match and main_title != real_title and subtitle and item_subtitle:
                        logger.debug(f"  Again Cond 3: main_title != real_title (True), subtitle='{subtitle}', item_subtitle='{item_subtitle}'")
                        title_match_cond3a = (main_title == item_title or short_main_title == item_title)
                        subtitle_match_cond3a = (subtitle in item_subtitle)
                        logger.debug(f"    Title Match: {title_match_cond3a}, Subtitle Match: {subtitle_match_cond3a}")
                        if title_match_cond3a and subtitle_match_cond3a:
                            maybe_match = True
                            logger.debug(f"    Maybe match found via Again Cond 3.")

                    # Condition 4/5 (Details - Again): Title/Subtitle matches primary/alternate
                    if details and not maybe_match:
                        logger.debug(f"  Checking Details (Again)...")
                        for i, detail_entry in enumerate(details):
                            primary = detail_entry.get('primary', '')
                            secondary = detail_entry.get('secondary', '')
                            # Check title match first
                            cond4a_exact = (real_title == primary or short_title == primary)
                            cond4a_alt = any(alt_primary.startswith(f"{real_title} (") or alt_primary.startswith(f"{short_title} (") for alt_primary in details_alternate_primary)
                            logger.debug(f"    Details[{i}] Again Cond 4 Check: Exact -> {cond4a_exact}, Alt -> {cond4a_alt}")
                            if cond4a_exact or cond4a_alt:
                                maybe_match = True
                                logger.debug(f"    Maybe match found via Again Cond 4 (Details - Title Match).")
                                break
                            # Check subtitle match if title didn't match and subtitle exists
                            elif main_title != real_title and subtitle:
                                cond5a_main_match = (main_title in primary or short_main_title in primary)
                                cond5a_sub_match = (subtitle in secondary or subtitle in primary)
                                logger.debug(f"    Details[{i}] Again Cond 5 Check: Main -> {cond5a_main_match}, Sub -> {cond5a_sub_match}")
                                if cond5a_main_match and cond5a_sub_match:
                                    maybe_match = True
                                    logger.debug(f"    Maybe match found via Again Cond 5 (Details - Subtitle Match).")
                                    break
                        if not maybe_match: logger.debug(f"  No maybe match found in Details (Again).")

                    # Condition 4/5 (Contains - Again): Title/Subtitle matches primary/alternate
                    if contains and not maybe_match:
                         logger.debug(f"  Checking Contains (Again)...")
                         for i, contain_entry in enumerate(contains):
                             primary = contain_entry.get('primary', '')
                             secondary = contain_entry.get('secondary', '')
                             # Check title match first
                             cond4c_exact = (real_title == primary or short_title == primary)
                             cond4c_alt = any(alt_primary.startswith(f"{real_title} (") or alt_primary.startswith(f"{short_title} (") for alt_primary in contains_alternate_primary)
                             logger.debug(f"    Contains[{i}] Again Cond 4 Check: Exact -> {cond4c_exact}, Alt -> {cond4c_alt}")
                             if cond4c_exact or cond4c_alt:
                                 maybe_match = True
                                 logger.debug(f"    Maybe match found via Again Cond 4 (Contains - Title Match).")
                                 break
                             # Check subtitle match if title didn't match and subtitle exists
                             elif main_title != real_title and subtitle:
                                 cond5c_main_match = (main_title in primary or short_main_title in primary)
                                 cond5c_sub_match = (subtitle in secondary or subtitle in primary)
                                 logger.debug(f"    Contains[{i}] Again Cond 5 Check: Main -> {cond5c_main_match}, Sub -> {cond5c_sub_match}")
                                 if cond5c_main_match and cond5c_sub_match:
                                     maybe_match = True
                                     logger.debug(f"    Maybe match found via Again Cond 5 (Contains - Subtitle Match).")
                                     break
                         if not maybe_match: logger.debug(f"  No maybe match found in Contains (Again).")

                    # Final Check (Again): Title matches item title, but item has subtitle
                    if not maybe_match and item_subtitle is not None:
                        logger.debug(f"  Final Again Maybe Check: item_subtitle is not None ('{item_subtitle}')")
                        if real_title == item_title or short_title == item_title:
                            maybe_match = True
                            logger.debug(f"    Maybe match found via Final Again Check.")

                else: # Director not found, but not in "no director" search context (unexpected state?)
                     logger.warning(f"Director not found for '{real_title}' at {library_name}, but not in expected 'no director' search context. Skipping 'maybe' checks.")

            else: # This case should logically not happen if director_found is boolean
                logger.error(f"Error determining director presence for '{real_title}' at {library_name}.")


            logger.debug(f"--- Final Match Status ---")
            logger.debug(f"add_it: {add_it}")
            logger.debug(f"maybe_match: {maybe_match}")

            # --- Yield Item based on match status and physical format ---
            should_yield_item = False
            note_for_item = ""
            possible_note_for_item = "" # Note specifically for 'possible' list
            best_status_update = initial_best_preference
            library_list_for_item = []
            possible_list_for_item = [] # For maybe matches

            # Check physical format availability
            has_bd = 'Blu-ray Disc' in format_str
            has_dvd = 'DVD' in format_str and 'Blu-ray' not in format_str
            is_physical = has_bd or has_dvd

            logger.debug(f"Format Check: format_str='{format_str}', has_bd={has_bd}, has_dvd={has_dvd}, is_physical={is_physical}")

            # Scenario 1: Definite match (director found) AND physical format
            if add_it and is_physical:
                logger.debug(f"Yield Check: Definite match (Director Found) and physical format found.")
                should_yield_item = True
                # Logic for definite matches based on 'best' preference and year
                if initial_best_preference == 'BD':
                    logger.debug(f"  Pref=BD: has_bd={has_bd}")
                    if has_bd:
                        if target_edition_year is None: # No specific year needed
                            library_list_for_item = [library_name]
                            note_for_item = "" # Clear note, definite match
                            best_status_update = 'BD'
                            logger.debug(f"    Yielding: BD found, no target year. Added to libraries.")
                        else: # Specific year needed
                            year_matches = f"{target_edition_year}" in format_str
                            logger.debug(f"    Target Year Check: target='{target_edition_year}', format='{format_str}', match={year_matches}")
                            if year_matches:
                                library_list_for_item = [library_name] # Correct year found!
                                note_for_item = "" # Clear note
                                best_status_update = 'BD'
                                logger.debug(f"    Yielding: BD found, target year MATCH. Added to libraries.")
                            else: # Found BD but wrong/no year
                                note_for_item = f"{library_name} has BD (edition year mismatch/unspecified: '{format_str}')"
                                best_status_update = 'BD' # Still BD, but warn user
                                # Add to library list so pipeline tracks it in bd_libraries
                                library_list_for_item = [library_name]
                                logger.debug(f"    Yielding: BD found, target year MISMATCH. Added to libraries (for tracking) and notes.")
                    elif has_dvd: # Wanted BD, found DVD
                        note_for_item = f"{library_name} has it on DVD ({format_str})"
                        # library_list_for_item remains empty
                        # best_status_update remains 'BD' (preference)
                        logger.debug(f"    Yielding: Pref BD, found DVD. Added to notes.")
                elif initial_best_preference == 'None': # User didn't prefer BD
                    logger.debug(f"  Pref=None: has_bd={has_bd}, has_dvd={has_dvd}")
                    if has_bd:
                        library_list_for_item = [library_name] # Found BD, add it
                        best_status_update = 'BD' # Upgrade status
                        note_for_item = "" # Clear note
                        logger.debug(f"    Yielding: Pref None, found BD. Added to libraries, best updated.")
                    elif has_dvd:
                        library_list_for_item = [library_name] # Found DVD, add it
                        note_for_item = f"{library_name} has it on DVD ({format_str})" # Note the format
                        # best_status_update remains 'None'
                        logger.debug(f"    Yielding: Pref None, found DVD. Added to libraries.")

            # Scenario 2: Potential (maybe) match AND physical format
            elif maybe_match and is_physical:
                logger.debug(f"Yield Check: Potential (maybe) match and physical format found.")
                should_yield_item = True # Yield to record as possible
                # Format the note for the 'possible' list, similar to post_netflix
                if item_subtitle:
                    possible_note_for_item = f"{library_name} (Possible): {item_title}: {item_subtitle} on {format_str}"
                else:
                    possible_note_for_item = f"{library_name} (Possible): {item_title} on {format_str}"
                possible_list_for_item = [possible_note_for_item] # Assign the note
                # Keep initial best preference, don't add to libraries, add to possible
                logger.debug(f"    Yielding: Potential match. Added to possible list: '{possible_note_for_item}'")

            # Scenario 3: Match (definite or maybe) but NOT physical format
            elif (add_it or maybe_match) and not is_physical:
                logger.debug(f"Yield Check: Match or maybe, but format is not physical ('{format_str}').")
                should_yield_item = True # Yield to record the non-physical format note
                note_for_item = f"{library_name} has it on non-physical format: {format_str}"
                # Keep initial best preference, don't add to libraries or possible
                logger.debug(f"    Yielding: Non-physical format found. Added to notes.")

            # Scenario 4: No match or not relevant
            else: # No match (neither add_it nor maybe_match) or not physical and no match
                logger.debug(f"Yield Check: No match or not physical. No item yielded for this detail page.")

            # --- Final Yield Decision ---
            logger.debug(f"Final Yield Decision: should_yield_item = {should_yield_item}")
            if should_yield_item:
                # Determine formats_found for this specific item yield
                item_formats = []
                if has_bd:
                    item_formats.append('BD')
                # Append DVD only if it's DVD-only or if we yield for a non-physical note/possible match involving DVD
                if has_dvd:
                     # Add DVD if it's a definite match or a maybe match
                    if add_it or maybe_match:
                        item_formats.append('DVD')
                # Handle case where it's not physical but we still yield a note/possible
                elif (add_it or maybe_match) and not is_physical and 'DVD' in format_str:
                     item_formats.append('DVD') # Record that DVD was mentioned

                # Determine year_match_status for pipeline aggregation
                item_year_match_status = None
                # Check only applies if we were looking for a specific BD year AND found BD
                if 'BD' in item_formats and target_edition_year is not None:
                    # Use the variable we calculated earlier if available
                    if 'year_matches' in locals():
                         item_year_match_status = year_matches
                    # Fallback logic if variable not in scope for some reason
                    elif library_list_for_item:
                        item_year_match_status = True
                        logger.debug("Setting year_match_status = True (library added)")
                    # Definite mismatch adds a specific note
                    elif "edition year mismatch" in note_for_item:
                        item_year_match_status = False
                        logger.debug("Setting year_match_status = False (mismatch note found)")
                    # Otherwise (e.g., maybe_match), year match status is considered false/not applicable here
                    else:
                        item_year_match_status = False # Default assumption if unclear
                        logger.debug("Setting year_match_status = False (default for BD found, year specified, but no clear match signal)")

                # Create a NEW MovieItem just for this specific library result
                movie_item = MovieItem()
                movie_item['title'] = meta['movie']['title'] # Original title
                movie_item['release_year'] = release_year # Use RELEASE year for item
                movie_item['director'] = meta['movie']['director'] # Original director
                movie_item['best'] = best_status_update # Best format status based on this result
                movie_item['year'] = meta['movie'].get('year', 'None') # Original target year input
                # Populate list fields based on whether it was a definite or maybe match
                movie_item['libraries'] = library_list_for_item # Populated only if definite, physical match
                movie_item['notes'] = [note for note in [note_for_item] if note] # Add note if not empty
                movie_item['possible'] = possible_list_for_item # Add possible note if maybe_match
                # Add temporary fields for pipeline aggregation
                movie_item['formats_found'] = item_formats
                movie_item['year_match_status'] = item_year_match_status

                # Log the final item before yielding
                adapter = ItemAdapter(movie_item)
                logger.info(f"Yielding item for {library_name}: {adapter.asdict()}")
                yield movie_item

            logger.debug(f"--- Exiting parse_details for {response.url} ---")

        except json.JSONDecodeError:
            logger.error(f"Error parsing JSON for URL {response.url} in {library_name}", exc_info=True)
            # Do not yield anything, let this request end
        except Exception as e:
            logger.error(f"Unexpected error in parse_details for {response.url}: {e}", exc_info=True)
            # Do not yield anything, let this request end

    # Simplified handle_error - just log for now
    def handle_error(self, failure):
        """Handle request errors"""
        logger.error(f"Request Failed: {failure.request.url}, Error: {failure.value}",
                     # Optional: Log request meta for context
                     # extra={'meta': failure.request.meta}
                     )
        # Consider yielding a specific error item if needed by pipeline, otherwise just log