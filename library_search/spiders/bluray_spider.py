# library_search/spiders/bluray.py

import scrapy
import re
import urllib.parse
import pandas as pd
from library_search.spiders.base_spider import BaseLibrarySpider
from library_search.items import BlurayMetaItem
from library_search.utils import prepare_title

class BluraySpider(BaseLibrarySpider):
    """
    Spider for checking physical format availability on Blu-ray.com
    Uses 'release_year' from input for movie identification.
    Corrected version: Fixes bugs and optimizes Selenium usage.
    """
    name = 'bluray'

    def create_search_request(self, row, index):
        """Create search request for Blu-ray.com"""
        # Get movie details from the row (pandas Series)
        try:
            # Make sure keys match your Excel headers exactly (case-sensitive)
            title = str(row['title'])
            # Use .get() for safety in case column is missing sometimes
            # Ensure 'release_year' column exists in your input Excel file
            release_year_raw = row.get('release_year', '')
            release_year = str(release_year_raw) if not pd.isna(release_year_raw) else ''

            # --- Validate Release Year ---
            if not (release_year.isdigit() and len(release_year) == 4):
                self.logger.warning(f"[BluraySpider] Invalid or missing 'release_year' ('{release_year_raw}') for title '{title}' at index {index}. Search may fail or be less accurate.")
                effective_year = '' # Use empty string if year is invalid/missing
            else:
                effective_year = release_year
            
            # Use prepare_title to get a potentially simpler title for searching
            _, _, _, main_title_for_search, _, _ = prepare_title(title)
            # If prepare_title didn't simplify it, use the original title just in case
            search_keyword = main_title_for_search if main_title_for_search else title
            self.logger.info(f"[BluraySpider] Using '{search_keyword}' for original title: '{title}'")
            query_title_encoded = urllib.parse.quote_plus(search_keyword) # URL encode the title for the search query

            # Create movie item - store the RELEASE year in the item's 'year' field for matching
            bluray_meta_item = BlurayMetaItem(
                title=title,
                release_year=effective_year, # Store the validated release_year here for matching
                status="Pending",
                has_4k=False,
                bd_release_count=0,
                has_dvd=False
            )

            # Prepare query using standard URL encoding for query parameters
            # This replaces the previous manual .replace() calls
            url = (f'https://www.blu-ray.com/search/?quicksearch=1&quicksearch_country=US'
                   f'&quicksearch_keyword={query_title_encoded}&section=theatrical') # Use the encoded title

            # Create request - The search results page *does* often require JS rendering
            return scrapy.Request(
                url=url,
                callback=self.parse_search_results,
                meta={
                    'bluray_meta_item': bluray_meta_item,
                    'movie_index': index,
                    'use_selenium': True, # Keep Selenium for the main search results page
                    'main_title_for_search': search_keyword # Pass the keyword used for search
                },
                errback=self.handle_error
            )
        except KeyError as e:
            self.logger.error(f"[BluraySpider] Missing expected column header in input file: {e}. Skipping row index {index}.")
            return None
        except Exception as e:
            self.logger.error(f"[BluraySpider] Error creating request for row index {index}: {e}", exc_info=True)
            return None

    def parse_search_results(self, response):
        """Parse search results from Blu-ray.com"""
        bluray_meta_item = response.meta['bluray_meta_item']
        # --- Use the year stored in movie_item (which is the release_year) ---
        target_year = bluray_meta_item.get('release_year', '') # Get release_year from item
        original_title = bluray_meta_item.get('title', '[Unknown Title]')  # Full title for logging/comparison
        main_title_for_search = response.meta.get('main_title_for_search', original_title) # Use original as fallback

        self.logger.debug(f"Parsing Blu-ray results for '{original_title}' ({target_year}). Using simplified title '{main_title_for_search}' for matching. URL: {response.url}")

        # Optional: Log more of the response if debugging selectors
        # self.logger.debug(f"Blu-ray Response Body (partial): {response.text[:1500]}")

        # Check for no results
        if 'Sorry, your search for' in response.text:
            self.logger.info(f"Blu-ray.com reported 'no results' for '{original_title}' ({target_year})")
            bluray_meta_item['status'] = 'Not found on Blu-ray.com'
            bluray_meta_item['has_4k'] = False
            bluray_meta_item['bd_release_count'] = 0
            bluray_meta_item['has_dvd'] = False
            yield bluray_meta_item # Yield the item with "Not found"
            return # Stop processing here

        # Select all potential movie links.
        potential_links = response.css('div.figure a.hoverlink[data-globalproductid]') # Selector found using scrapy shell

        self.logger.debug(f"Found {len(potential_links)} potential using selector 'div.figure a.hoverlink[data-globalproductid]'.")

        product_id = None

        for link in potential_links:
            # Extract alt text and product ID from this link
            alt_text = link.css('::attr(alt)').get().strip()
            current_id = link.css('::attr(data-globalproductid)').get() # Already selected the link, just get the attribute

            if not alt_text or not current_id:
                continue # Skip if either is missing
        
            # Check if the alt text contains the essential part of the title AND the target year
            # Use original_title or a simplified version for contains check
            is_title_match = original_title.lower() in alt_text.lower() or main_title_for_search.lower() in alt_text.lower()
            is_year_match = f"{target_year}" in alt_text

            self.logger.debug(f"Checking link with alt='{alt_text}' ID='{current_id}'. Title match: {is_title_match}, Year match: {is_year_match}")

            if is_title_match and is_year_match:
                self.logger.info(f"Found matching link for '{original_title}' ({target_year}) with ID: {current_id}")
                product_id = current_id # Store the product ID
                break # Stop searching if we found a match

        # --- Process if a Product ID was found ---
        if product_id:
            # Request release information from the AJAX endpoint
            ajax_url = f'https://www.blu-ray.com/products/menu_ajax.php?p={product_id}&c=20&action=showreleases'
            self.logger.debug(f"Found product_id {product_id} for '{original_title}'. Requesting releases from {ajax_url}")
            yield scrapy.Request(
                url=ajax_url,
                callback=self.parse_bluray_releases,
                meta={'bluray_meta_item': bluray_meta_item},
                errback=self.handle_error
            )
        else:
            # Loop finished WITHOUT finding a suitable product_id. Try canonical fallback.
            self.logger.debug("No specific title/year match found in links. Checking canonical link as fallback.")
            canonical = response.css('link[rel="canonical"]::attr(href)').get()
            if canonical:
                # Extract the product ID from the canonical URL
                match = re.search(r'(\d+)/?$', canonical)
                if match:
                    product_id = match.group(1)
                    self.logger.info(f"Found product_id {product_id} from canonical link fallback: {product_id}")
                    ajax_url = f'https://www.blu-ray.com/products/menu_ajax.php?p={product_id}&c=20&action=showreleases'
                    self.logger.debug(f"Requesting releases for fallback ID {product_id} from {ajax_url}")
                    yield scrapy.Request(
                        url=ajax_url,
                        callback=self.parse_bluray_releases,
                        meta={'bluray_meta_item': bluray_meta_item},
                        errback=self.handle_error
                    )
                    # Use 'return' here because we yielded the request and don't want to fall through
                    return
            # If still no product_id after loop AND canonical fallback, then report failure
            self.logger.warning(f"Could not find product_id on Blu-ray.com search results for '{original_title}' ({target_year})")
            bluray_meta_item['status'] = 'Not found on Blu-ray.com'
            yield bluray_meta_item # Yield the item with "Not found on Blu-ray.com"


    def parse_bluray_releases(self, response):
        """Parse release information from Blu-ray.com AJAX response.
        Counts Blu-ray releases and checks for 4K/DVD presence.
        Populates a BlurayMetaItem."""
        bluray_meta_item = response.meta['bluray_meta_item']
        title_for_log = bluray_meta_item.get('title', '[Unknown Title]')
        self.logger.debug(f"Parsing Blu-ray AJAX releases response for '{title_for_log}'. URL: {response.url}")
        # Optional: Log the response text for detailed debugging
        # self.logger.debug(f"AJAX Response body for '{title_for_log}':\n{response.text}")

        #Initialize fields for BlurayMetaItem
        status = 'Pending' # Default status
        has_4k = False
        bd_release_count = 0
        has_dvd = False
        found_physical_header = False # Flag to track if any relevant header was seen
        bd_listing_error = False # Flag for specific BD listing issue

        # Find all section header elements (h2 tags with the specific class)
        section_headers = response.css('h2.oswaldcollection')

        if not section_headers:
            # This case might mean no releases listed at all, or structure changed significantly
            self.logger.warning(f"No format section headers (h2.oswaldcollection) found in AJAX response for '{title_for_log}'. Assuming no physical releases.")
            status = 'No physical releases' # Assume none if headers missing
        else:
            self.logger.debug(f"Found {len(section_headers)} section headers in AJAX response for '{title_for_log}'.")
            # Iterate through the headers found
            for header in section_headers:
                # Extract all text within the header, concatenate, and strip whitespace
                header_text = "".join(header.xpath('.//text()').getall()).strip()
                self.logger.debug(f"Checking section header text: '{header_text}'")

                # Check for keywords indicating physical formats within the header text
                # Use 'in' for flexibility (e.g., header might just say "Blu-ray")
                # Check for 4K
                if '4K Blu-ray' in header_text or 'Ultra HD' in header_text:
                    has_4k = True
                    found_physical_header = True
                    self.logger.debug("-> Found '4K' format indicator in header.")

                # Check for DVD
                # Use 'elif' only if DVD shouldn't be counted if 4K/BD header also exists (unlikely)
                # Using 'if' allows multiple flags to be true if headers are combined/weird
                if 'DVD' in header_text:
                    has_dvd = True
                    found_physical_header = True
                    self.logger.debug("-> Found 'DVD' format indicator in header.")

                # Check for Blu-ray AND count releases listed under it
                if 'Blu-ray' in header_text and '4K' not in header_text: # Avoid double-counting 4K section as BD
                    found_physical_header = True
                    self.logger.debug("-> Found 'Blu-ray' format indicator in header. Counting releases...")
                    # Find the immediately following sibling div which contains the releases
                    release_container_div = header.xpath('./following-sibling::div[1]')
                    if release_container_div:
                        # Count the actual release links within that container
                        # Assumes each release has an 'a' tag with class 'hoverlink'
                        release_links = release_container_div.css('a.hoverlink')
                        bd_release_count = len(release_links)
                        self.logger.debug(f"-> Counted {bd_release_count} Blu-ray release links.")
                    else:
                        # If the div container is missing, log a warning but assume at least one release exists
                        self.logger.warning(f"Found Blu-ray header for '{title_for_log}', but couldn't find the following div container to count releases.")
                        bd_release_count = 1 # Header exists but content is missing
                        bd_listing_error = True # Set the flag for special status

            # Set final status based on whether any relevant header was found
            if bd_listing_error:
                # Special status takes precedence if the BD listing was weird
                status = 'Physical Releases Found (BD listing error)'
            elif found_physical_header:
                status = 'Physical Releases Found'
            else:
                # If headers existed but none matched 4K/BD/DVD, assume no physical releases
                status = 'Relevant headers found, but none matched 4K/BD/DVD keywords'
                self.logger.info(f"Relevant headers found, but none matched 4K/BD/DVD keywords for '{title_for_log}'.")
        
        # Update the item with the parsed data before yielding
        self.logger.info(f"Final status for '{title_for_log}': status='{status}', 4K={has_4k}, BD Count={bd_release_count}, DVD={has_dvd}")
        #Populate and yield the BlurayMetaItem
        bluray_meta_item['status'] = status
        bluray_meta_item['has_4k'] = has_4k
        bluray_meta_item['bd_release_count'] = bd_release_count
        bluray_meta_item['has_dvd'] = has_dvd
        yield bluray_meta_item

    def handle_error(self, failure):
        """Handle request errors by yielding an item with an error status."""
        # Log the error and the failed request
        self.logger.error(f"Request Failed: {failure.request.url}, Error: {failure.value}",
                          exc_info=True) # Log full traceback for unexpected errors

        # Attempt to retrieve the movie_item from the failed request's meta
        # Check if 'failure.request' exists before accessing its 'meta'
        if failure.request and hasattr(failure.request, 'meta') and 'bluray_meta_item' in failure.request.meta:
            bluray_meta_item = failure.request.meta['bluray_meta_item']
            title = bluray_meta_item.get('title', '[Unknown Title]') # Get title for logging
            # Determine appropriate error status based on which URL failed
            if 'blu-ray.com/products' in failure.request.url:
                # Error likely occurred during the AJAX release check
                error_msg = 'Release Check Failed'
            elif 'blu-ray.com/search' in failure.request.url:
                # Error likely occurred during the initial search request
                error_msg = 'Search Failed'
            else:
                error_msg = 'Unknown Processing Error' # More specific than 'Internet Failure'

            self.logger.error(f"Setting status to '{error_msg}' for movie '{title}' due to request failure.")

            # Populate the item with error status and default format values
            bluray_meta_item['status'] = error_msg
            bluray_meta_item['has_4k'] = False
            bluray_meta_item['bd_release_count'] = 0
            bluray_meta_item['has_dvd'] = False

            # Yield the item so it appears in the output file with the error status
            yield bluray_meta_item
        else:
             # Log if we couldn't even get the item from meta to report the error against
             self.logger.error("Could not retrieve bluray_meta_item from failed request meta. Cannot yield specific error item.")