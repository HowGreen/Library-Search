import pandas as pd
from itemadapter import ItemAdapter
import logging
import re # Import re for note parsing in run.py (though not used here)
from pathlib import Path
from scrapy.exceptions import NotConfigured
from scrapy.exceptions import CloseSpider
# Import item classes to check types
from library_search.items import MovieItem, BlurayMetaItem

logger = logging.getLogger(__name__)

try:
    # This will work when running via `python run.py`
    from __main__ import crawl_results_data
    logger.debug("Successfully imported crawl_results_data from __main__ (running via run.py).")
except ImportError:
    # This will likely run when using `scrapy shell` or other entry points
    logger.warning("Could not import crawl_results_data from __main__. "
                   "Assuming not running via run.py (e.g., scrapy shell). "
                   "Pipeline shared state will not work correctly.")
    # Provide a default placeholder so the pipeline code doesn't crash,
    # although state sharing won't function as intended in this context.
    crawl_results_data = {'movies_df': None}


# --- MoviePipeline (Handles library search items) ---
class MoviePipeline:
    """
    Process movie items (MovieItem) from library searches:
    - Ensures 'libraries', 'notes', 'possible' are lists of non-empty strings.
    - Handles NaN/None for other specific fields ('best', 'year').
    - Ensures other fields are appropriate simple types (like strings).
    """
    def process_item(self, item, spider):
        # Ensure this pipeline only processes MovieItem
        if not isinstance(item, MovieItem):
            return item # Pass other item types through unchanged

        adapter = ItemAdapter(item)
        # (Keep the previously corrected MoviePipeline logic here)
        # ... (logic to ensure list fields are lists, handle NaNs, etc.) ...
        logging.debug(f"[MoviePipeline] Received MovieItem: {adapter.asdict()}")
        list_fields = ['libraries', 'notes', 'possible']

        # Ensure all expected list fields are at least initialized as empty lists if missing
        for field in list_fields:
             if field not in adapter:
                  adapter[field] = []
        
        # Process all fields in the item
        for field_name, current_value in adapter.items():
            # Use original_value for logging before potential modification
            original_value_repr = repr(current_value)
            logging.debug(f"[MoviePipeline] Processing field: '{field_name}', Value: {original_value_repr}, Type: {type(current_value)}")

            # --- Handle List Fields ---
            if field_name in list_fields:
                processed_list = [] # Start with an empty list for the processed value
                if pd.isna(current_value) or current_value is None:
                    # If input is None or NaN, the result is an empty list
                    processed_list = []
                    logging.debug(f"[MoviePipeline] Field '{field_name}' is None/NaN, setting to [].")
                elif isinstance(current_value, list):
                    # If it's already a list, clean it: convert items to string, strip, filter empty
                    processed_list = [
                        str(v).strip() for v in current_value
                        if v is not None and str(v).strip() # Ensure not None and not empty/whitespace after stripping
                    ]
                    logging.debug(f"[MoviePipeline] Field '{field_name}' is a list, cleaned to: {processed_list!r}")
                else:
                    # If it's a single value (not None/NaN, not a list), convert to string, strip,
                    # and put in a list if not empty.
                    str_value = str(current_value).strip()
                    if str_value:
                        processed_list = [str_value]
                        logging.debug(f"[MoviePipeline] Field '{field_name}' is a single value, converted to list: {processed_list!r}")
                    else:
                        # If the single value becomes empty after stripping, result is empty list
                        processed_list = []
                        logging.debug(f"[MoviePipeline] Field '{field_name}' is an empty single value, setting to [].")

                adapter[field_name] = processed_list # Assign the processed list back

            # --- Handle Other Specific Fields (NaN/None) ---
            elif field_name in ['best', 'year']:
                if pd.isna(current_value) or current_value is None:
                    adapter[field_name] = 'None' # Use string 'None' for explicit missing value
                    logging.debug(f"[MoviePipeline] Field '{field_name}' is None/NaN, setting to 'None'.")
                elif not isinstance(current_value, str):
                     adapter[field_name] = str(current_value) # Ensure it's a string otherwise

            # --- Handle Generic Fields (Ensure simple types or string) ---
            else: # Handle other fields like title, director, release_year
                 # Check for NaN/None in any other field
                 if pd.isna(current_value):
                     # Decide what to do with NaN in other fields (e.g., title, director).
                     # Setting to empty string is often safe for Excel.
                     adapter[field_name] = '' # Use empty string for NaN in generic fields
                     logging.debug(f"[MoviePipeline] Field '{field_name}' is NaN, setting to empty string.")
                 # Allow None to pass through for fields like title/director if appropriate
                 # elif current_value is None: pass
                 # Convert other non-simple types to string if they aren't already
                 elif not isinstance(current_value, (str, int, float, bool, list)) and current_value is not None:
                      adapter[field_name] = str(current_value)
                      logging.debug(f"[MoviePipeline] Converted complex type to string for '{field_name}': {adapter[field_name]!r}")

        logging.debug(f"[MoviePipeline] Final processed item state: {adapter.asdict()}")
        return item # Return original item (adapter modifies it in place)


class ExcelWriterPipeline:
    """
    Save all processed items to an Excel spreadsheet.
    Handles two modes:
    1. Blu-ray Meta Run: Collects BlurayMetaItems, merges with input, saves specific columns.
    2. Library Search Run: Uses a shared DataFrame managed by run.py. Aggregates list-based fields
    ('libraries', 'notes', 'possible') from MovieItems into the shared DataFrame. Final saving
    and processing happens in run.py.
    """

    def __init__(self):
        self.is_bluray_meta_run = False # Flag to determine run type
        self.movies_df = None         # For aggregation in library run
        self.input_df = None          # For merging in bluray run
        self.bluray_items = []        # To collect items in bluray run
        # --- Fields for Library Aggregation ---
        # Fields from MovieItem whose lists should be aggregated (unique append)
        self.aggregate_list_fields = ['libraries', 'notes', 'possible']
        # Define fields that should just be overwritten by the latest value during library run
        self.overwrite_fields = ['release_year', 'director', 'best', 'year']
        # Fields to aggregate library names based on format/match status
        self.format_tracking_list_fields = ['bd_libraries', 'dvd_libraries', 'bd_year_match_libraries']

        # Define expected output columns for both modes
        self.bluray_output_cols = ['title', 'release_year', 'status', '4K_Available', 'BD_Count', 'DVD_Available', 'best', 'year']
        # Define columns needed during library processing (will be augmented in open_spider)
        self.library_base_cols = ['title', 'release_year', 'director', 'best', 'year'] # From input
        logger.info("ExcelWriterPipeline initialized.")

    @classmethod
    def from_crawler(cls, crawler):
        # <<< --- GET SHARED DATA FROM SETTINGS --- >>>
        pipeline = cls() # Create instance
        pipeline.shared_data = crawl_results_data # Assign directly from import
        logger.debug("[Pipeline.from_crawler] Assigned pipeline.shared_data from imported module variable.")
        
        return pipeline # Return the instance with shared data              
    
    def open_spider(self, spider):
        """
        Initialize based on the spider being run.
        - Blu-ray run: Loads input file for merging.
        - Library run: Retrieves or initializes the DataFrame in the shared_data dictionary,
                       ensuring all necessary aggregation columns exist.
        """
        logger.info(f"ExcelWriterPipeline opening for spider '{spider.name}'.")           
        
        self.is_bluray_meta_run = (spider.name == 'bluray') # Check if it's a Blu-ray run

        if self.is_bluray_meta_run:
            logger.info("Pipeline configured for Blu-ray Meta run (using Module Variable).")
            self.bluray_items = [] # Initialize list to store items from spider
            # *** Determine input file for bluray run based on settings ***
            # Use PIPELINE_INPUT_FILE if set, otherwise fall back to spider.input_file (though settings should always be set now)
            pipeline_load_path_str = spider.settings.get('PIPELINE_INPUT_FILE', getattr(spider, 'input_file', None))

            if not pipeline_load_path_str:
                logger.error(f"Spider '{spider.name}' is missing expected 'PIPELINE_INPUT_FILE' setting or 'input_file' attribute. Cannot load input data for merge.")
                self.input_df = pd.DataFrame(columns=['title', 'release_year']) # Default to prevent errors
            else:
                try:
                    input_path_for_bluray = Path(pipeline_load_path_str).resolve()
                    logger.info(f"Blu-ray run PIPELINE attempting to load input for merge from: {input_path_for_bluray}")

                    # Check if the resolved path actually exists
                    if not input_path_for_bluray.exists():
                        logger.error(f"Input file for Blu-ray merge not found: {input_path_for_bluray}. Blu-ray output might be incomplete.")
                        # Create a minimal input_df structure if file is missing
                        self.input_df = pd.DataFrame(columns=['title', 'release_year'])
                    else:
                        # Try reading the specified columns from the Excel file
                        logger.info(f"Attempting to load input for Blu-ray merge from: {input_path_for_bluray}")
                        xls = pd.ExcelFile(input_path_for_bluray)
                        required_cols = ['title', 'release_year'] # + best, year needed? Currently do not need to add 'best' or 'year' to the required_cols list in open_spider unless you intend to change the logic in close_spider to utilize those original values from the input file in the final Blu-ray output
                        available_cols = xls.book.worksheets[0].max_column # Basic check if file has columns
                        if available_cols > 0: # Simplified check: assumes columns exist if file isn't totally empty
                            # Read only required columns if possible, handle potential errors
                            try:                  
                                self.input_df = pd.read_excel(input_path_for_bluray, usecols=required_cols)
                                # Ensure required cols are actually present after loading
                                if not all(col in self.input_df.columns for col in required_cols):
                                    logger.error(f"Input file {input_path_for_bluray} loaded but missing required columns {required_cols}.")
                                    self.input_df = pd.DataFrame(columns=required_cols)
                                else:
                                    # Ensure key columns are strings for reliable merge later on
                                    # Handle potential NaN values before converting to string
                                    self.input_df['title'] = self.input_df['title'].astype(str).fillna('')
                                    self.input_df['release_year'] = self.input_df['release_year'].astype(str).fillna('')
                                    logger.info(f"Loaded {len(self.input_df)} movies from original input {input_path_for_bluray} for merge.")
                            except ValueError as ve: # Handles case where usecols finds no matching columns
                                logger.error(f"Error reading required columns from {input_path_for_bluray}: {ve}. Assuming missing columns.")
                                self.input_df = pd.DataFrame(columns=required_cols)
                        else:
                            logger.error(f"Input file {input_path_for_bluray} appears empty or lacks expected sheet structure.")
                            self.input_df = pd.DataFrame(columns=required_cols)
                except Exception as e:
                    # Handle errors during file reading (e.g., file corrupted, wrong format, missing columns)
                    logger.error(f"Error loading original input file {input_path_for_bluray} for Blu-ray run: {e}. Output might be incomplete.", exc_info=True)
                    # Default to empty DataFrame on error
                    self.input_df = pd.DataFrame(columns=['title', 'release_year'])                 

        else: # It's a library search run (or DefaultSpider in shell)
            logger.info("Pipeline configured for Library Search run (using Shared Data).")            
            if self.shared_data.get('movies_df') is None:
                # --- This is the FIRST library spider run (Pass 1) ---
                logger.info("No existing DataFrame found in shared data. Initializing from spider's input file.")

                # Get the original input file path from the spider instance
                original_input_file = getattr(spider, 'input_file', None)
                if not original_input_file:
                    logger.error(f"Spider '{spider.name}' missing 'input_file'. Cannot initialize DataFrame.")
                    # Handle error - maybe create empty DF or raise exception
                    self.movies_df = pd.DataFrame(columns=self.library_base_cols + self.aggregate_list_fields + self.format_tracking_list_fields)
                    self.shared_data['movies_df'] = self.movies_df # Store empty DF
                    return # Exit open_spider if we can't load initial data
                
                input_path = Path(original_input_file).resolve()
                if not input_path.exists():
                    logger.error(f"Original input file '{input_path}' not found. Cannot initialize DataFrame.")
                    self.movies_df = pd.DataFrame(columns=self.library_base_cols + self.aggregate_list_fields + self.format_tracking_list_fields)
                    self.shared_data['movies_df'] = self.movies_df # Store empty DF
                    return

                try:
                    # Load the initial structure
                    initial_df = pd.read_excel(input_path)
                    logger.info(f"Loaded initial structure with {len(initial_df)} movies from {input_path}")

                    # --- Prepare DataFrame Columns (similar to original logic) ---
                    self.movies_df = initial_df # Start with loaded data

                    # --- Define ALL columns needed for library processing ---
                    all_library_cols = self.library_base_cols + self.aggregate_list_fields + self.format_tracking_list_fields

                    expected_dtypes = {
                        'title': 'str',
                        'release_year': 'str', # Keep as string to match yielded items
                        'director': 'str',
                        'best': 'str',         # String for 'BD', 'None', etc.
                        'year': 'str',         # Keep as string
                        'libraries': 'object', # For lists
                        'notes': 'object',     # For lists
                        'possible': 'object',   # For lists
                        'bd_libraries': 'object', # Format tracking
                        'dvd_libraries': 'object', # Format tracking
                        'bd_year_match_libraries': 'object' # Format tracking
                    }

                    logger.debug("Preparing DataFrame columns for library processing...")
                    current_length = len(self.movies_df) # Get length for initializing lists if needed

                    # Loop through all columns that *should* exist for processing
                    for col in all_library_cols:
                        # Determine the expected data type for this column
                        dtype = expected_dtypes.get(col, 'object')

                        if col not in self.movies_df.columns:
                            # --- Handle MISSING columns ---
                            logger.debug(f"Adding missing column '{col}' with intended dtype {dtype}.")
                            if dtype == 'object':
                                # Initialize missing list/object columns directly with empty lists
                                self.movies_df[col] = [[] for _ in range(current_length)]
                                logger.debug(f"Initialized missing column '{col}' with empty lists.")
                            elif dtype == 'str':
                                 # Initialize missing string columns as empty strings
                                 self.movies_df[col] = ''
                                 logger.debug(f"Initialized missing column '{col}' with empty strings.")
                            else:
                                 # Initialize other missing columns with pandas NA
                                 self.movies_df[col] = pd.NA
                                 logger.debug(f"Initialized missing column '{col}' with pd.NA.")
                        else:
                            # --- Handle EXISTING columns ---
                            logger.debug(f"Column '{col}' found. Ensuring dtype {dtype}.")
                            try:
                                if dtype == 'object':
                                    # Ensure existing object column contains lists
                                    if self.movies_df[col].dtype != 'object':
                                         logger.debug(f"Converting existing column '{col}' (dtype: {self.movies_df[col].dtype}) to object type.")
                                         self.movies_df[col] = self.movies_df[col].astype(object)
                                    # Apply lambda robustly
                                    self.movies_df[col] = self.movies_df[col].apply(
                                        lambda x: [] if pd.isna(x) or x is None else (x if isinstance(x, list) else [str(x)])
                                    )
                                    logger.debug(f"Ensured existing object column '{col}' contains lists.")
                                elif dtype == 'str':
                                    # Ensure existing string columns handle NaN
                                    if self.movies_df[col].dtype != 'str' and self.movies_df[col].dtype != 'object':
                                        logger.debug(f"Converting existing column '{col}' (dtype: {self.movies_df[col].dtype}) to str type.")
                                        if pd.api.types.is_numeric_dtype(self.movies_df[col]):
                                            self.movies_df[col] = pd.to_numeric(self.movies_df[col], errors='coerce').astype('Int64')
                                            self.movies_df[col] = self.movies_df[col].astype(str).replace('<NA>', 'None')
                                        else:
                                            self.movies_df[col] = self.movies_df[col].fillna('None').astype(str)
                                    self.movies_df[col] = self.movies_df[col].fillna('None')
                            except Exception as e:
                                 logger.error(f"Could not ensure existing column '{col}' has dtype {dtype}: {e}.", exc_info=True)

                    logger.debug("Finished column preparation loop.")
                    logger.debug(f"DF Info after preparation:\n{self.movies_df.info()}")

                    # Store the prepared DataFrame in shared data
                    self.shared_data['movies_df'] = self.movies_df
                    logger.info("Stored initialized/prepared DataFrame in shared data.")

                except Exception as e:
                    # Handle errors during file loading or the preparation loop
                    logger.error(f"Error loading or preparing initial DataFrame from {input_path}: {e}", exc_info=True)
                    all_library_cols = self.library_base_cols + self.aggregate_list_fields + self.format_tracking_list_fields
                    self.movies_df = pd.DataFrame(columns=all_library_cols)
                    for col in self.aggregate_list_fields + self.format_tracking_list_fields:
                         if col in self.movies_df.columns:
                            self.movies_df[col] = [[] for _ in range(len(self.movies_df))]
                    self.shared_data['movies_df'] = self.movies_df

            else:
                # --- This is a SUBSEQUENT library spider run (Pass 2) ---
                logger.info("Retrieving existing DataFrame from shared data.")
                self.movies_df = self.shared_data['movies_df']

                # Add a check to ensure it's actually a DataFrame
                if not isinstance(self.movies_df, pd.DataFrame):
                    logger.error(f"Data retrieved from shared_data['movies_df'] is not a DataFrame (Type: {type(self.movies_df)}). Resetting to empty.")
                    # Attempt to define columns even when resetting
                    all_library_cols = self.library_base_cols + self.aggregate_list_fields + self.format_tracking_list_fields
                    self.movies_df = pd.DataFrame(columns=all_library_cols)
                    # Initialize list columns
                    for col in self.aggregate_list_fields + self.format_tracking_list_fields:
                         self.movies_df[col] = [[] for _ in range(len(self.movies_df))] # Requires df length if recreating
                    self.shared_data['movies_df'] = self.movies_df
                else:
                    logger.info(f"Retrieved DataFrame with {len(self.movies_df)} rows from shared data. Checking columns...")
                    # Ensure all necessary columns exist in subsequent runs
                    all_library_cols = self.library_base_cols + self.aggregate_list_fields + self.format_tracking_list_fields
                    for col in all_library_cols:
                         if col not in self.movies_df.columns:
                              logger.warning(f"Adding missing column '{col}' to existing DataFrame.")
                              # Initialize list columns correctly
                              if col in self.aggregate_list_fields + self.format_tracking_list_fields:
                                   self.movies_df[col] = [[] for _ in range(len(self.movies_df))]
                              else:
                                   self.movies_df[col] = None # Or appropriate default

    def process_item(self, item, spider):
        """Append item to list (Blu-ray run) or aggregate into DataFrame (Library run)."""

        adapter = ItemAdapter(item)

        if self.is_bluray_meta_run:
            # --- Blu-ray Run ---
            # Only process BlurayMetaItem during bluray runs
            if isinstance(item, BlurayMetaItem):
                logger.debug(f"[Pipeline-BlurayRun] Processing item: {adapter.asdict()}")
                self.bluray_items.append(adapter.asdict())  # Append to list
            else:
                logger.warning(f"[Pipeline-BlurayRun] Received unexpected item type {type(item)}. Skipping.")
        else:
            # --- Library Run ---
            # Only process MovieItem during library runs
            if isinstance(item, MovieItem):
                # --- Library Aggregation Logic ---
                item_dict = adapter.asdict()
                title = item_dict.get('title')

                # Convert title from item to string for matching DF's string title column
                title = str(title) # Ensure title used for matching is string
                if not title:
                    logger.warning(f"[Pipeline-LibRun] Item missing title from {spider.name}. Skipping.")
                    return item

                # Ensure the shared DataFrame is valid
                if self.movies_df is None or self.movies_df.empty:
                    logger.error(f"[Pipeline-LibRun] Shared DataFrame is missing or empty when processing item for '{title}'. Skipping.")
                    return item

                # Find DataFrame row index(es) using the string title column
                try:
                    matches = self.movies_df[self.movies_df['title'] == title]
                except Exception as e:
                    logger.error(f"[Pipeline-LibRun] Error matching title '{title}' in DataFrame: {e}. Skipping item.", exc_info=True)
                    return item # Skip if matching fails

                if matches.empty:
                    logger.warning(f"[Pipeline-LibRun] Title '{title}' from {spider.name} not found in DataFrame. Item not aggregated.")
                    return item
                
                row_index = matches.index[0]
                if len(matches) > 1:
                    logger.warning(f"[Pipeline-LibRun] Multiple rows found for title '{title}'. Updating first match at index {row_index}.")
    
                # --- Aggregation/Update Logic from previous step ---
                logger.debug(f"[Pipeline-LibRun] Aggregating item for title '{title}' at index {row_index}")
                try:
                    # --- Get data from incoming item ---
                    libraries_list = item_dict.get('libraries', []) # Get the list, default to empty list
                    library_name = libraries_list[0] if libraries_list else None # Get first element only if list has elements
                    formats_found = item_dict.get('formats_found', [])
                    year_match_status = item_dict.get('year_match_status') # Could be True, False, None
                    new_notes = item_dict.get('notes', [])
                    new_possible = item_dict.get('possible', [])
                    new_best_status = item_dict.get('best') # Status from this specific item

                    # --- Update Format Tracking Lists ---
                    if library_name:
                        # Ensure target columns are lists
                        for col_name in self.format_tracking_list_fields:
                            current_val = self.movies_df.at[row_index, col_name]
                            if not isinstance(current_val, list):
                                logger.warning(f"Correcting non-list column '{col_name}' at index {row_index} (was {type(current_val)}) before appending.")
                                self.movies_df.at[row_index, col_name] = []

                        # Add to bd_libraries if BD found
                        if 'BD' in formats_found:
                            current_bd_libs = self.movies_df.at[row_index, 'bd_libraries']
                            if library_name not in current_bd_libs:
                                current_bd_libs.append(library_name)                                
                                logger.debug(f"Added '{library_name}' to 'bd_libraries' at index {row_index}")
                                # Add to bd_year_match_libraries ONLY if year matched
                                if year_match_status is True:
                                     current_bd_year_match_libs = self.movies_df.at[row_index, 'bd_year_match_libraries']
                                     if library_name not in current_bd_year_match_libs:
                                         current_bd_year_match_libs.append(library_name)
                                         logger.debug(f"Added '{library_name}' to 'bd_year_match_libraries' (Year Match) at index {row_index}")

                        # Add to dvd_libraries if DVD found
                        if 'DVD' in formats_found:
                            current_dvd_libs = self.movies_df.at[row_index, 'dvd_libraries']
                            if library_name not in current_dvd_libs:
                                current_dvd_libs.append(library_name)
                                logger.debug(f"Added '{library_name}' to 'dvd_libraries' at index {row_index}")

                    # --- Aggregate List Fields (notes, possible) ---
                    # We don't aggregate 'libraries' anymore, it's reconstructed in run.py
                    for key in ['notes', 'possible']:
                         new_values = item_dict.get(key, [])
                         if not new_values: continue # Skip if item has no new values for this key

                         current_list = self.movies_df.at[row_index, key]
                         # Ensure current DF value is a list
                         if not isinstance(current_list, list):
                              logger.warning(f"Correcting non-list column '{key}' at index {row_index} before aggregation.")
                              current_list = []  # Initialize as list if it wasn't

                         # Combine, ensuring uniqueness
                         updated_list = current_list + [v for v in new_values if v not in current_list]
                         if updated_list != current_list:
                              self.movies_df.at[row_index, key] = updated_list
                              logger.debug(f"Updated list field '{key}' at index {row_index} to: {updated_list}")

                    # --- Update 'best' Status ---
                    # Logic: If current 'best' is 'BD', keep it.
                    # If current 'best' is 'None' or 'DVD', update it if new item has 'BD'.
                    current_best = self.movies_df.at[row_index, 'best'] # Ensure string comparison
                    if current_best != 'BD' and new_best_status == 'BD':
                        self.movies_df.at[row_index, 'best'] = 'BD'
                        logger.debug(f"Updated 'best' status at index {row_index} from '{current_best}' to 'BD'.")
                    elif pd.isna(current_best) or str(current_best).strip() in ('', 'None'):
                        # If current is effectively None, take the new status if it's not None/empty
                        if new_best_status and not pd.isna(new_best_status):
                             self.movies_df.at[row_index, 'best'] = str(new_best_status)
                             logger.debug(f"Updated 'best' status at index {row_index} from None to '{new_best_status}'.")

                except Exception as e:
                    logger.error(f"[Pipeline-LibRun] Error processing item fields for '{title}' at index {row_index}: {e}", exc_info=True)

            else: # Unexpected item type during library run
                logger.warning(f"[Pipeline-LibRun] Received unexpected item type {type(item)}. Skipping.")

        return item # Return item unmodified

    def close_spider(self, spider):
        """
        Save results based on the run type.
        - Blu-ray run: Performs final merge, processing, and saves to Excel.
        - Library run: Does nothing. Library run saving happens in run.py.
        """
        logger.info(f"ExcelWriterPipeline closing for spider '{spider.name}'.")

        if self.is_bluray_meta_run:
            logger.info(f"Performing final processing and saving for Blu-ray run.")
            # Get the target path from settings
            # This assumes OUTPUT_FILE is set correctly in run.py for the bluray crawl
            output_target_path_str = spider.settings.get('OUTPUT_FILE', 'bluray_fallback.xlsx')
            output_target_path = Path(output_target_path_str).resolve()
            logger.info(f"Target output file for Blu-ray run: {output_target_path}")
            # --- Save Logic for Blu-ray Meta Run ---
            final_df = None # Initialize final_df
            if not self.bluray_items:
                logger.warning("No Blu-ray items were collected. Preparing empty DataFrame based on input.")
                if self.input_df is None or self.input_df.empty:
                    logger.warning("Input DF missing or empty; creating structure from BlurayMetaItem fields.")
                    # Define columns based on BlurayMetaItem fields + required input cols
                    output_df_columns = ['title', 'release_year'] + list(BlurayMetaItem.fields.keys())
                    output_df_columns = list(dict.fromkeys(output_df_columns)) # Ensure unique, preserve order somewhat
                    final_df = pd.DataFrame(columns=output_df_columns)
                else:
                      logger.info("Creating empty output structure from input file columns for merge.")
                      final_df = self.input_df[['title', 'release_year']].copy()
                      # Ensure all BlurayMetaItem fields exist as columns
                      for col in list(BlurayMetaItem.fields.keys()):
                          if col not in final_df.columns: final_df[col] = None
            else:
                output_df = pd.DataFrame(self.bluray_items)
                logger.debug(f"Columns in collected output_df: {list(output_df.columns)}")
                if self.input_df is None or self.input_df.empty:
                     logger.error("Input DataFrame not loaded or empty for Blu-ray run merge. Output will only contain processed items.")
                     final_df = output_df # Fallback
                else:
                    logger.info(f"Merging {len(output_df)} processed Blu-ray items with {len(self.input_df)} input movies.")
                    try:
                        merge_keys = ['title', 'release_year']
                        logger.debug(f"Merge Keys: {merge_keys}")
                        logger.debug(f"Columns in input_df before merge: {list(self.input_df.columns)}")

                        # Ensure keys exist in input_df
                        if not all(key in self.input_df.columns for key in merge_keys):
                            logger.error(f"Input DataFrame is missing required merge columns: {merge_keys}. Cannot merge accurately.")
                            final_df = output_df # Fallback
                        # Ensure keys exist in output_df BEFORE trying to merge or cast types
                        elif not all(key in output_df.columns for key in merge_keys):
                             logger.error(f"Output DataFrame (from items) is missing required merge columns: {merge_keys}. Columns present: {list(output_df.columns)}. Cannot merge accurately.")
                             final_df = output_df # Fallback
                        else:
                            # Ensure merge keys are same type (string) in both DFs
                            output_df['title'] = output_df['title'].astype(str).astype(str).fillna('')
                            output_df['release_year'] = output_df['release_year'].astype(str).astype(str).fillna('')
                            self.input_df['title'] = self.input_df['title'].astype(str).astype(str).fillna('')
                            self.input_df['release_year'] = self.input_df['release_year'].astype(str).astype(str).fillna('')

                            input_base_df = self.input_df[merge_keys].drop_duplicates(subset=merge_keys)
                            logger.debug(f"Input base for merge shape: {input_base_df.shape}")
                            logger.debug(f"Output DF for merge shape: {output_df.shape}")

                            # Perform merge
                            final_df = pd.merge(input_base_df, output_df, on=merge_keys, how='left')
                            logger.debug("Merge completed successfully.")

                    except KeyError as ke:
                         logger.error(f"KeyError during merge preparation/execution: Missing key '{ke}'. Saving raw processed data.", exc_info=True)
                         final_df = output_df # Fallback - attempt to save processed items only
                    except ValueError as ve:
                        logger.error(f"ValueError during merge, possibly duplicate column names: {ve}. Saving raw processed data.", exc_info=True)
                        final_df = output_df # Fallback
                    except Exception as e:
                        logger.error(f"Unexpected error during merge: {e}. Saving raw processed data.", exc_info=True)
                        final_df = output_df # Fallback

            # --- Fill NaNs and Format Columns (apply to final_df) ---
            if final_df is not None and not final_df.empty:
                logger.info("Formatting final DataFrame for Blu-ray run.")
                # Add columns if they were missing from final_df before fillna
                for col in ['status', 'has_4k', 'bd_release_count', 'has_dvd']:
                    if col not in final_df.columns: final_df[col] = None

                # Fill NaN values
                final_df['status'] = final_df['status'].fillna("Not Processed")
                final_df['has_4k'] = final_df['has_4k'].fillna(False)
                final_df['bd_release_count'] = final_df['bd_release_count'].fillna(0).astype(int)
                final_df['has_dvd'] = final_df['has_dvd'].fillna(False)

                # Convert booleans to Yes/No (Create new columns)
                final_df['4K_Available'] = final_df['has_4k'].apply(lambda x: 'Yes' if x else 'No')
                final_df['DVD_Available'] = final_df['has_dvd'].apply(lambda x: 'Yes' if x else 'No')

                # Rename count column and status
                final_df = final_df.rename(columns={'bd_release_count': 'BD_Count', 'status':'status'})

                # Add 'best' and 'year' columns based on scrape results / defaults
                logger.info("Adding 'best' and 'year' columns for Blu-ray output.")
                # Create 'best' column based on BD_Count
                if 'BD_Count' in final_df.columns:
                    # Ensure BD_Count is treated as numeric for comparison
                    try:
                        # Convert potentially non-numeric data safely
                        bd_counts = pd.to_numeric(final_df['BD_Count'], errors='coerce').fillna(0)
                        final_df['best'] = bd_counts.apply(lambda count: 'BD' if count > 0 else 'None')
                        logger.debug("Created 'best' column  based on BD_Count.")
                    except Exception as e:
                        logger.debug(f"Error creating 'best' column based on BD_Count: {e}. Defaulting to 'None'.")
                        final_df['best'] = 'None'
                else:
                    logger.error("Cannot create 'best' column: 'BD_Count' column not found after rename.")
                    final_df['best'] = 'None' # Default to None if BD_Count is missing
                
                # Create 'year' column, always 'None' (as string)
                final_df['year'] = 'None'
                logger.debug("Created 'year' column with 'None'.")
                
                # Select and order final columns - ensure they exist before selecting
                logger.debug(f"Final DataFrame columns before selection: {final_df.columns.tolist()}")
                # Use self.bluray_output_cols defined in __init__
                final_columns_ordered = [col for col in self.bluray_output_cols if col in final_df.columns]
                # Check if expected columns are present
                missing_cols = [col for col in self.bluray_output_cols if col not in final_df.columns]
                if missing_cols:
                    logger.warning(f"Expected output columns missing from DataFrame before saving: {missing_cols}")
                logger.info(f"Selecting final columns: {final_columns_ordered}")
                final_df = final_df[final_columns_ordered]

                # --- Save to Excel ---
                logger.info(f"Saving final Blu-ray meta DataFrame ({len(final_df)} rows) to {output_target_path}")
                try:
                    output_target_path.parent.mkdir(parents=True, exist_ok=True)
                    final_df.to_excel(output_target_path, index=False, engine='openpyxl')
                    logger.info(f"Successfully saved Blu-ray meta results to {output_target_path}")
                except Exception as e:
                    logger.error(f"Error saving Blu-ray meta Excel file to {output_target_path}: {e}", exc_info=True)
            # This else block aligns with the 'if final_df is not None...'
            # It runs ONLY if the initial check found the DataFrame was empty or None
            else:
                logger.error("Final DataFrame for Blu-ray run is empty or None. Nothing to save.")


        else: # Library Search Run
            # This block is now minimal, as the main processing and saving is handled in run.py
            logger.info(f"Library Search run finished processing items for spider '{spider.name}'.")
            # Log final state of aggregated DF for debugging
            if isinstance(self.movies_df, pd.DataFrame):
                 logger.info(f"Final aggregated DataFrame has {len(self.movies_df)} rows.")
                 logger.debug(f"Final DF head:\n{self.movies_df.head().to_string()}")
                 # Check list columns specifically
                 list_cols_to_check = self.aggregate_list_fields + self.format_tracking_list_fields
                 for col in list_cols_to_check:
                      if col in self.movies_df.columns:
                           non_lists = self.movies_df[col].apply(lambda x: not isinstance(x, list)).sum()
                           if non_lists > 0:
                                logger.warning(f"Column '{col}' contains {non_lists} non-list entries after aggregation!")
            else:
                 logger.warning("Aggregated movies_df is not a DataFrame.")
            logger.info("Final processing and saving for Library Search runs are handled in run.py.")
            # No saving action needed here for library runs
            pass
