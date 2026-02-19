"""
Library Search - A Scrapy project to search libraries for movies
Uses CrawlerRunner for potentially better control over sequential runs.
"""

import re
import argparse
import logging
from pathlib import Path
import pandas as pd
import sys # For exit code handling
# --- Required Twisted imports ---
from twisted.internet import reactor, defer
# --- Use CrawlerRunner ---
from scrapy.crawler import CrawlerRunner
from scrapy.utils.project import get_project_settings
from scrapy.utils.log import configure_logging
# Import utility if needed for analysis (e.g., getting priority list)
from library_search.utils import get_priority_libraries, get_library_configs

# --- Configure logging ---
# Use Scrapy's configure_logging to integrate better and avoid conflicts
configure_logging(install_root_handler=False)
logging.basicConfig(
    level=logging.INFO, # Default level, overridden by -v flag
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S',
    handlers=[
        logging.FileHandler("library_search.log", mode='w'), # Overwrite log each run
        logging.StreamHandler()
    ]
)

crawl_results_data = {'movies_df': None} # <<< DEFINE OUTSIDE crawl_main

logger = logging.getLogger(__name__)
# --- End Logging Setup ---

# --- Helper function to analyze results for stopping condition ---
def analyze_results_for_stopping_condition(results_df, priority_names_set):
    """
    Reads the results DataFrame and returns a list of movie titles that did *NOT*
    meet the stopping condition:
    - If best == 'BD', stop if found in priority library (checking year if applicable).
    - If best == 'None', stop *only* if a BD was found in a priority library.
    """
    titles_still_needing_search = []
    try:
        # Check if DataFrame is valid
        if results_df is None or not isinstance(results_df, pd.DataFrame) or results_df.empty:
            logger.warning("Cannot analyze results: Input DataFrame is None, not a DataFrame, or empty.")
            return None # Indicate analysis failure

        df = results_df # Use the passed DataFrame
        logger.info(f"Analyzing results from DataFrame ({len(df)} rows) for stopping condition (Pass 2 Trigger).")

        # Ensure required columns exist for analysis
        required_cols = ['title', 'best', 'year', 'bd_libraries', 'dvd_libraries', 'bd_year_match_libraries']
        missing_cols = [col for col in required_cols if col not in df.columns]
        if missing_cols:
            logger.error(f"Input DataFrame is missing required columns for analysis: {missing_cols}. Cannot determine which movies need further searching.")
            return None # Indicate analysis failure

        for index, row in df.iterrows():
            title = row['title']
            # Ensure 'best' and 'year' are treated as strings, handling potential NaN/None
            current_best = str(row.get('best', 'None')).strip()
            if current_best in ('', 'nan'): current_best = 'None'
            target_year = str(row.get('year', 'None')).strip()
            if target_year in ('', 'nan'): target_year = 'None'
            target_year_specified = target_year != 'None'

            # Get the lists of libraries found, ensuring they are actually lists
            try:
                bd_libs_found = set(row.get('bd_libraries', []) if isinstance(row.get('bd_libraries'), list) else [])
                # dvd_libs_found = set(row.get('dvd_libraries', []) if isinstance(row.get('dvd_libraries'), list) else []) # No longer needed directly in this check
                bd_year_match_libs_found = set(row.get('bd_year_match_libraries', []) if isinstance(row.get('bd_year_match_libraries'), list) else [])
            except Exception as e:
                 logger.error(f"Error reading library list columns for '{title}' (Index {index}): {e}. Treating as empty.", exc_info=True)
                 bd_libs_found, bd_year_match_libs_found = set(), set()


            stopping_condition_met = False # Assume not met initially

            # --- Logic based on 'best' status ---
            if current_best == 'BD':
                logger.debug(f"Analyzing '{title}': best='BD', Target Year='{target_year}'")
                if target_year_specified:
                    # Check bd_year_match_libraries against priority
                    found_matching_bd_in_priority = any(lib_name in priority_names_set for lib_name in bd_year_match_libs_found)
                    logger.debug(f"  Target year specified. Found matching BD in priority: {found_matching_bd_in_priority} (Libs: {bd_year_match_libs_found})")
                    if found_matching_bd_in_priority:
                        stopping_condition_met = True
                else:
                    # Check bd_libraries against priority
                    found_any_bd_in_priority = any(lib_name in priority_names_set for lib_name in bd_libs_found)
                    logger.debug(f"  No target year. Found *any* BD in priority: {found_any_bd_in_priority} (Libs: {bd_libs_found})")
                    if found_any_bd_in_priority:
                        stopping_condition_met = True

            else: # best is 'None' (It should only be 'None' if not 'BD' after pipeline processing)
                logger.debug(f"Analyzing '{title}': best='{current_best}'")
                # Stop *only* if a BD was found in a priority library.
                found_bd_in_priority = any(lib_name in priority_names_set for lib_name in bd_libs_found)
                logger.debug(f"  Found BD in priority: {found_bd_in_priority} (Libs: {bd_libs_found})")
                if found_bd_in_priority:
                    stopping_condition_met = True
                # If no BD was found in priority, stopping_condition_met remains False, triggering Pass 2

            # --- Add to list if stopping condition NOT met ---
            if not stopping_condition_met:
                logger.info(f"Movie '{title}' did NOT meet stopping condition. Adding to Pass 2.")
                titles_still_needing_search.append(title)
            else:
                 logger.debug(f"Movie '{title}' met stopping condition. Pass 2 not needed for this title.")

    except Exception as e:
        logger.error(f"Error analyzing results DataFrame for Pass 2 trigger: {e}", exc_info=True)
        return None # Indicate analysis failure

    return titles_still_needing_search

# --- Main Asynchronous Crawl Logic ---
@defer.inlineCallbacks # Decorator needed for yielding Deferreds (like runner.crawl)
def crawl_main(args, parser): # Pass parser to get default value later
    """Main asynchronous logic controlling the crawl passes."""
    global crawl_results_data # Clarifies intent to modify global
    final_status = {"success": True} # Overall status tracker
    all_configs = [] # Initialize config list

    # --- Reset shared state at start of run ---
    crawl_results_data['movies_df'] = None # <<< RESET HERE
    logger.info("Reset shared dictionary 'crawl_results_data'.")

    # --- Determine effective output filename ---
    # Handle special case where only bluray runs and output is default
    effective_output_file = args.output_file
    # Check if ONLY bluray flag is set (and not any library flags or --all)
    is_library_run_requested = (args.bibliocommons or args.aspen or args.encore or
                                args.polaris or args.vega or args.all) # Add any other new spiders here
    is_bluray_only = args.bluray and not is_library_run_requested
    is_output_default = args.output_file == parser.get_default('output_file')

    if is_bluray_only and is_output_default:
        effective_output_file = 'bluray_run.xlsx'
        logger.info(f"Run includes Blu-ray spider only and no output file specified. Defaulting output to: {effective_output_file}")

    # --- Path Handling ---
    try:
        input_path = Path(args.input_file).resolve()
        output_path = Path(effective_output_file).resolve() # Final destination
        # Define intermediate file paths based on the final output name
        nodirector_input_path = input_path.with_name(f"{input_path.stem}.nodirector{input_path.suffix}")
    except Exception as path_e:
         logger.error(f"Error resolving file paths: {path_e}", exc_info=True)
         final_status["success"] = False
         defer.returnValue(final_status)

    # Check if initial input exists *after* resolving paths
    if not input_path.exists():
        logger.error(f"Initial input file not found: {input_path}")
        final_status["success"] = False
        defer.returnValue(final_status) # Return failure status

    log_level = 'DEBUG' if args.verbose else 'INFO'
    logger.info(f"Input file: {input_path}")
    logger.info(f"Final Output file: {output_path}")
    logger.info(f"Intermediate NoDirector input file: {nodirector_input_path}")
    logger.info(f"Setting log level to: {log_level}")

    # --- Prepare Base Scrapy Settings ---
    try:
        settings = get_project_settings()
        base_settings_dict = settings.copy_to_dict()
        base_settings_dict['LOG_LEVEL'] = log_level
        # OUTPUT_FILE will be set per crawl pass if needed (e.g., for bluray)
    except Exception as settings_e:
         logger.error(f"Error getting project settings: {settings_e}", exc_info=True)
         final_status["success"] = False
         defer.returnValue(final_status)

    # --- Determine Workflow ---
    run_library_search = (args.bibliocommons or args.aspen or args.encore or
                          args.polaris or args.vega or args.all)  # Add other flags here if created
    # Blu-ray search runs ONLY if -d is specified explicitly
    run_bluray_search = args.bluray

    # Default behavior if no specific flags are given
    if not run_library_search and not run_bluray_search: # Corrected logic: if neither is requested
        logger.info("No specific spider flag provided, running default: Library Search passes.")
        run_library_search = True

    # --- Load Library Configs ---
    if run_library_search:
        try:
            all_configs = get_library_configs()
            logger.debug(f"Loaded {len(all_configs)} library configurations from utils.py")
        except Exception as e:
            logger.error(f"Failed to load library configurations from utils.py: {e}. Cannot determine spiders for library search.", exc_info=True)
            all_configs = []
            # If library search was intended but configs failed, mark as failure
            final_status["success"] = False
            # No need to return yet, allow bluray search if requested

    # ==================================================
    # === Library Pass 1: With Director             ===
    # ==================================================
    library_pass1_completed = False # Initialize before the block
    spiders_to_run_pass1 = [] # Initialize list of spiders for Pass 1

    if run_library_search and final_status["success"]: # Proceed only if configs loaded ok (if needed)
        logger.info(">>> Starting Library Search Pass 1 (with director)...")
        current_settings_dict_pass1 = base_settings_dict.copy()
        logger.debug(f"run.py: Yielding crawl job; pipeline will use imported 'crawl_results_data'.")

        # --- Try block covers spider selection and yielding crawls for Pass 1 ---
        try:
            if not all_configs:
                 logger.warning("Skipping spider selection as library configurations failed to load.")
            else:
                # --- BiblioCommons ---
                if args.all or args.bibliocommons:
                    has_bibliocommons_config = any(cfg['type'] == 'bibliocommons' for cfg in all_configs)
                    if has_bibliocommons_config:
                        spiders_to_run_pass1.append('bibliocommons')
                    elif args.bibliocommons: # Log warning only if specific flag was used
                        logger.warning("Flag --bibliocommons used, but no libraries with type 'bibliocommons' found in utils.py configurations. Skipping this spider.")

                # --- Aspen ---
                if args.all or args.aspen:
                    # Assuming 'aspen_discovery' is the type string used in utils.py
                    has_aspen_config = any(cfg['type'] == 'aspen_discovery' for cfg in all_configs)
                    if has_aspen_config:
                        spiders_to_run_pass1.append('aspen') # Assuming spider name is 'aspen'
                    elif args.aspen:
                        logger.warning("Flag --aspen used, but no libraries with type 'aspen_discovery' found in utils.py configurations. Skipping this spider.")

                # --- Encore ---
                if args.all or args.encore:
                    has_encore_config = any(cfg['type'] == 'encore' for cfg in all_configs)
                    if has_encore_config:
                        spiders_to_run_pass1.append('encore')
                    elif args.encore:
                        logger.warning("Flag --encore used, but no libraries with type 'encore' found in utils.py configurations. Skipping this spider.")

                # --- Polaris ---
                if args.all or args.polaris:
                    has_polaris_config = any(cfg['type'] == 'polaris' for cfg in all_configs)
                    if has_polaris_config:
                        spiders_to_run_pass1.append('polaris')
                    elif args.polaris:
                        logger.warning("Flag --polaris used, but no libraries with type 'polaris' found in utils.py configurations. Skipping this spider.")

                # --- Vega ---
                if args.all or args.vega:
                    has_vega_config = any(cfg['type'] == 'vega_discover' for cfg in all_configs)
                    if has_vega_config:
                        # Decide if you need a separate 'vega' spider or if 'aspen' handles it
                        # Assuming a separate spider for this example:
                        spiders_to_run_pass1.append('vega_discover') # Use consistent spider name
                    elif args.vega:
                        logger.warning("Flag --vega used, but no libraries with type 'vega_discover' found in utils.py configurations. Skipping this spider.")
                # Add other library spider checks here as needed

            # Ensure unique list if multiple conditions match (e.g., --all and --bibliocommons)
            spiders_to_run_pass1 = list(dict.fromkeys(spiders_to_run_pass1)) # Ensure unique

            # --- Check if Spiders Selected and Execute ---
            if not spiders_to_run_pass1 and run_library_search: # Only log if library search was intended
                logger.warning("No library spiders selected to run for Pass 1.")
                # If no spiders run, Pass 1 didn't strictly "complete" in terms of producing data
                library_pass1_completed = False
            else:
                logger.info(f"Spiders selected for Pass 1: {spiders_to_run_pass1}")

                # --- Pass 1 Execution ---
                # (Make sure current_settings_dict_pass1 is defined correctly)                
                runner_instance_p1 = CrawlerRunner(current_settings_dict_pass1) # Pass modified settings
                yielded_pass1 = False
                # Pass director_search_context=True in meta
                request_meta_pass1 = {'director_search_context': True}
                # Yield crawl jobs for all selected spiders for Pass 1
                for spider_name in spiders_to_run_pass1:
                    logger.info(f"    Yielding Pass 1 crawl for spider: {spider_name}, Input: {input_path}, Director Context: True")
                    yield runner_instance_p1.crawl(spider_name,
                                                   input_file=str(input_path),
                                                   # Pass meta for context
                                                   meta=request_meta_pass1
                                                   )
                    yielded_pass1 = True # Set flag to indicate at least one crawl was yielded

                library_pass1_completed = yielded_pass1
                if yielded_pass1:
                    logger.info("Pass 1 crawl jobs yielded.")
                    # Check results after yield (basic check)
                    if 'movies_df' in crawl_results_data and isinstance(crawl_results_data['movies_df'], pd.DataFrame):
                         logger.info(f"run.py check: crawl_results_data['movies_df'] is a DataFrame with {len(crawl_results_data['movies_df'])} rows AFTER Pass 1 yield.")
                    else:
                         logger.warning("run.py check: crawl_results_data['movies_df'] is not a valid DataFrame AFTER Pass 1 yield.")
                else:
                    # If no crawls were yielded (e.g., selection resulted in empty list)
                    logger.info("No Pass 1 crawl jobs were yielded. Pass 1 marked incomplete.")

        # --- Outer Except block ---
        # This catches errors from config loading (if re-raised), spider selection,
        # runner creation, or yielding the crawl jobs.
        except Exception as e:
            logger.error(f"Error during Library Search Pass 1 setup or yielding: {e}", exc_info=True)
            final_status["success"] = False
            library_pass1_completed = False # Ensure flag is False on error

    # ==================================================
    # === Library Pass 2: Analyze & No Director      ===
    # ==================================================
    needs_pass_2 = False
    titles_to_retry = [] # Initialize list of titles needing retry

    # Check if Pass 1 completed successfully before attempting analysis
    # Also requires run_library_search flag to be true
    if run_library_search and library_pass1_completed and final_status["success"]:
        logger.info(">>> Analyzing results from Pass 1 to determine need for Pass 2 (no director)...")
        try:
            pass1_results_df = crawl_results_data.get('movies_df')
            # Check if the DataFrame exists before analyzing
            if pass1_results_df is None or pass1_results_df.empty:
                logger.error("Cannot analyze for Pass 2: DataFrame from Pass 1 is missing or empty. Check Pass 1 errors.")
            else:
                priority_names_set = set(get_priority_libraries()) # Get set for efficient lookup
                logger.debug(f"Analyzing using priority libraries: {priority_names_set}")
                # This function reads the pass 1 output and returns titles needing retry
                titles_to_retry = analyze_results_for_stopping_condition(pass1_results_df, priority_names_set)

                if titles_to_retry is None:
                    # This indicates an error occurred *within* analyze_results_for_stopping_condition
                    logger.error("Analysis of Pass 1 results failed (returned None). Skipping Pass 2.")
                    final_status["success"] = False # Mark as failure if analysis function indicated error
                elif titles_to_retry:
                    logger.info(f"Found {len(titles_to_retry)} movies needing director-less search.")
                    # --- Create Input File for Pass 2 ---
                    # (This try block is nested because it depends on titles_to_retry being a list)
                    try:
                        # --- Create Input File for Pass 2 ---
                        full_df = pass1_results_df # Read results from pass 1
                        if 'title' in full_df.columns:
                            # *** Creates DataFrame with ONLY titles_to_retry ***
                            nodirector_df = full_df[full_df['title'].isin(titles_to_retry)].copy() # Use .copy()
                            # Keep original input columns needed for the spider
                            input_columns = ['title', 'release_year', 'director', 'best', 'year']
                            # Filter columns, assign to a NEW variable name for clarity
                            nodirector_df_filtered = nodirector_df[[col for col in input_columns if col in nodirector_df.columns]]
                            # *** Saves the FILTERED data to nodirector_input_path ***
                            nodirector_df_filtered.to_excel(nodirector_input_path, index=False, engine='openpyxl')
                            # Add row count to log message
                            logger.info(f"Created input file for Pass 2: {nodirector_input_path} with {len(nodirector_df_filtered)} rows.")
                            needs_pass_2 = True
                        else:
                            logger.error("Cannot create input for Pass 2: 'title' column missing in Pass 1 output.")
                            final_status["success"] = False
                            needs_pass_2 = False # Ensure Pass 2 doesn't run
                    except Exception as create_input_e:
                        logger.error(f"Error creating input file for Pass 2 ({nodirector_input_path}): {create_input_e}", exc_info=True)
                        final_status["success"] = False
                        needs_pass_2 = False # Don't proceed if input creation failed
                else:
                    # Analysis completed successfully, but no movies needed retry
                    logger.info("No movies require the director-less search pass based on analysis.")
                    needs_pass_2 = False
        except Exception as analysis_e:
            # Catch any unexpected errors during the analysis phase itself (e.g., reading priority libs)
            logger.error(f"Error during Pass 2 analysis phase: {analysis_e}", exc_info=True)
            final_status["success"] = False
            needs_pass_2 = False # Don't proceed if analysis failed
    elif run_library_search and not library_pass1_completed:
         logger.warning("Skipping Library Pass 2 analysis because Pass 1 did not complete successfully.")
    elif run_library_search and not final_status["success"]:
         logger.warning("Skipping Library Pass 2 analysis because overall status indicates failure.")

    # ==================================================
    # === Execute Library Pass 2 (if needed)         ===
    # ==================================================
    spiders_to_run_pass2 = []
    if run_library_search and needs_pass_2 and final_status["success"]:
        logger.info(">>> Starting Library Search Pass 2 (no director)...")
        current_settings_dict_pass2 = base_settings_dict.copy()

        try:
            # Determine Spiders for Pass 2 (same logic as Pass 1)
            if not all_configs:
                logger.error("Cannot determine spiders for Pass 2: Library configurations not available.")
            else:
                # ... (repeat spider selection logic from Pass 1) ...
                if args.all or args.bibliocommons:
                    if any(cfg.get('type') == 'bibliocommons' for cfg in all_configs): spiders_to_run_pass2.append('bibliocommons')
                if args.all or args.aspen:
                    if any(cfg.get('type') == 'aspen_discovery' for cfg in all_configs): spiders_to_run_pass2.append('aspen')
                if args.all or args.encore:
                    if any(cfg.get('type') == 'encore' for cfg in all_configs): spiders_to_run_pass2.append('encore')
                if args.all or args.polaris:
                    if any(cfg.get('type') == 'polaris' for cfg in all_configs): spiders_to_run_pass2.append('polaris')
                if args.all or args.vega:
                    if any(cfg.get('type') == 'vega_discover' for cfg in all_configs): spiders_to_run_pass2.append('vega_discover')

            spiders_to_run_pass2 = list(dict.fromkeys(spiders_to_run_pass2))

            if not spiders_to_run_pass2:
                 logger.warning("No library spiders selected to run for Pass 2.")
            else:
                 logger.info(f"Spiders selected for Pass 2: {spiders_to_run_pass2}")
                 # --- Execute Crawls for Pass 2 ---
                 runner_instance_p2 = CrawlerRunner(current_settings_dict_pass2)
                 # Pass director_search_context=False in meta
                 request_meta_pass2 = {'director_search_context': False}
                 for spider_name in spiders_to_run_pass2:
                     logger.info(f"    Yielding Pass 2 crawl for spider: {spider_name}, Input: {nodirector_input_path}, Director Context: False")
                     yield runner_instance_p2.crawl(spider_name,
                                                    input_file=str(nodirector_input_path),
                                                    # Pass meta for context
                                                    meta=request_meta_pass2
                                                    )
        except Exception as e:
            logger.error(f"Error during Library Search Pass 2 setup or yielding: {e}", exc_info=True)
            final_status["success"] = False
    elif run_library_search and needs_pass_2 and not final_status["success"]:
         logger.warning("Skipping Library Pass 2 execution because overall status indicates failure.")
    elif run_library_search and not needs_pass_2:
         logger.info("Skipping Library Pass 2 execution as analysis determined no movies required it.")

    # ==================================================
    # === Blu-ray Search (if requested)              ===
    # ==================================================
    # Determine the correct input file for Bluray spider
    # If library search ran, input is pass1_output. Otherwise, it's the original input.

    bluray_input_path_for_pipeline = input_path # Default if no library search runs
    if run_library_search and 'movies_df' in crawl_results_data and crawl_results_data['movies_df'] is not None:
        # If library search ran, Blu-ray should operate on the aggregated results
        # Blu-ray pipeline now loads this directly from the shared data if available
        # We just need to signal which file it *would* have loaded from if saving occurred mid-way
        logger.info("Library search ran. Blu-ray pipeline will use shared DataFrame.")
        # No intermediate file writing needed for Blu-ray input anymore.
        # Pipeline will use the in-memory DataFrame.
    elif run_library_search:
         logger.warning("Library search was requested but shared DataFrame is missing. Blu-ray input will default to initial input file.")

    if run_bluray_search and final_status["success"]:
        logger.info(f">>> Starting Blu-ray search...")
        # Blu-ray spider *reads* from the original input, but the *pipeline*
        # uses the shared DataFrame if library search ran.
        # Settings tell pipeline which file *would* have been input if not using shared data.
        current_settings_dict_bluray = base_settings_dict.copy()
        current_settings_dict_bluray['OUTPUT_FILE'] = str(output_path) # Final output path for bluray
        # Signal the *original* source for the pipeline's merge logic if shared data isn't used.
        current_settings_dict_bluray['PIPELINE_INPUT_FILE'] = str(input_path)
        # Add flag to indicate library search potentially ran
        current_settings_dict_bluray['LIBRARY_SEARCH_RAN'] = run_library_search

        logger.debug(f"Blu-ray Settings: OUTPUT_FILE='{current_settings_dict_bluray['OUTPUT_FILE']}', "
                     f"PIPELINE_INPUT_FILE='{current_settings_dict_bluray['PIPELINE_INPUT_FILE']}', "
                     f"LIBRARY_SEARCH_RAN={current_settings_dict_bluray['LIBRARY_SEARCH_RAN']}")

        try:
            logger.info(f"    Running spider: bluray, Input: {input_path}, Output: {output_path}")
            runner_instance_br = CrawlerRunner(current_settings_dict_bluray)
            # Blu-ray spider input_file should be the original spreadsheet
            yield runner_instance_br.crawl('bluray', input_file=str(input_path))
        except Exception as e:
            logger.error(f"Error during Blu-ray search: {e}", exc_info=True)
            final_status["success"] = False

    elif run_bluray_search and not final_status["success"]:
        logger.warning("Skipping Blu-ray search because overall status indicates failure.")

    # ==================================================
    # === Final Processing and Saving ==================
    # ==================================================
    logger.info(">>> Performing final data processing and saving...")
    try:
        final_df = crawl_results_data.get('movies_df')

        if final_df is None or not isinstance(final_df, pd.DataFrame) or final_df.empty:
            logger.warning("Final DataFrame in shared data is missing, not a DataFrame, or empty. Nothing to process or save.")
            if run_library_search and final_status["success"]: # If library crawls seemed ok but no data, mark as issue
                 logger.error("Marking run as unsuccessful due to missing final library search DataFrame.")
                 final_status["success"] = False
            # If only bluray ran, it saves its own file, so this isn't an error condition.
        elif not run_library_search:
             logger.info("Skipping final library data processing as only Blu-ray search was run.")
             # Blu-ray pipeline handles its own saving
        else: # We have library search data to process
            logger.info(f"Processing final library DataFrame ({len(final_df)} rows) before saving.")
            df_to_save = final_df.copy() # Work on a copy

            # --- Define Library Order and Priority ---
            try:
                library_display_order = [cfg['name'] for cfg in all_configs] if all_configs else []
                priority_libs_set = set(get_priority_libraries())
                logger.debug(f"Using priority libraries: {priority_libs_set}")
                logger.debug(f"Using display order: {library_display_order}")
            except Exception as e:
                logger.error(f"Error setting up library order/priority: {e}. Using empty priority set.", exc_info=True)
                priority_libs_set = set()
                                # Fallback display order if configs failed
                all_found_libs = set()
                for col in ['bd_libraries', 'dvd_libraries', 'bd_year_match_libraries']:
                    if col in df_to_save.columns:
                        # Explode and filter out potential non-string/NaN values before adding
                        valid_libs = df_to_save[col].explode().dropna().astype(str)
                        all_found_libs.update(valid_libs)
                library_display_order = sorted(list(all_found_libs))

            # --- Apply Final Filtering & Note Logic ---
            final_libraries_col = []
            final_notes_col = []

            logger.info("Starting final library/note filtering based on requirements...")
            for index, row in df_to_save.iterrows():
                title = row.get('title', f'Unknown Title (Index {index})')
                logger.debug(f"--- Processing Row {index}: '{title}' ---")

                # Ensure required columns exist and are sets/lists for processing
                try:
                    # Get library sets (handle potential non-list data robustly)
                    bd_libs = set(row.get('bd_libraries', []) if isinstance(row.get('bd_libraries'), list) else [])
                    dvd_libs = set(row.get('dvd_libraries', []) if isinstance(row.get('dvd_libraries'), list) else [])
                    bd_year_match_libs = set(row.get('bd_year_match_libraries', []) if isinstance(row.get('bd_year_match_libraries'), list) else [])

                    # Original aggregated notes from pipeline (before final filtering)
                    original_notes = row.get('notes', [])
                    original_notes = original_notes if isinstance(original_notes, list) else []

                    # Get best status and target year (ensure string, handle None/nan)
                    current_best = str(row.get('best', 'None')).strip()
                    if current_best in ('', 'nan'): current_best = 'None'
                    target_year = str(row.get('year', 'None')).strip() # Original year from input
                    if target_year in ('', 'nan'): target_year = 'None'
                    target_year_specified = target_year != 'None'

                    logger.debug(f"  Input: best='{current_best}', year='{target_year}'")
                    logger.debug(f"  Found: BD={bd_libs}, DVD={dvd_libs}, BD_YearMatch={bd_year_match_libs}")
                    logger.debug(f"  Original Notes: {original_notes}")

                except Exception as e:
                     logger.error(f"Error accessing data for row {index} ('{title}'): {e}. Skipping.", exc_info=True)
                     final_libraries_col.append([]) # Append empty lists on error
                     final_notes_col.append([])
                     continue # Skip to next row

                libs_to_output = []
                notes_to_output = [] # Start fresh for final notes

                # --- Determine Libraries and Notes based on Requirements ---

                # Case 1: Input best='None'
                if current_best == 'None':
                    logger.debug(f"  Case 1: best='None'")
                    priority_bd_holders = priority_libs_set.intersection(bd_libs)
                    non_priority_bd_holders = bd_libs - priority_libs_set

                    if priority_bd_holders:
                        logger.debug(f"    Found BD in Priority: {priority_bd_holders}. Showing only these.")
                        libs_to_output = [lib for lib in library_display_order if lib in priority_bd_holders]
                        # Note: best status already updated to 'BD' by pipeline if BD found anywhere
                    elif non_priority_bd_holders:
                        logger.debug(f"    Found BD only in Non-Priority: {non_priority_bd_holders}. Showing these.")
                        libs_to_output = [lib for lib in library_display_order if lib in non_priority_bd_holders]
                    else: # No BD found anywhere, check for DVDs
                        logger.debug(f"    No BD found. Checking for DVDs.")
                        # Check only dvd_libs now
                        priority_dvd_holders = priority_libs_set.intersection(dvd_libs)
                        non_priority_dvd_holders = dvd_libs - priority_libs_set
                        if priority_dvd_holders:
                             logger.debug(f"    Found DVD in Priority: {priority_dvd_holders}. Showing only these.")
                             libs_to_output = [lib for lib in library_display_order if lib in priority_dvd_holders]
                        elif non_priority_dvd_holders:
                             logger.debug(f"    Found DVD only in Non-Priority: {non_priority_dvd_holders}. Showing these.")
                             libs_to_output = [lib for lib in library_display_order if lib in non_priority_dvd_holders]
                        else:
                             logger.debug(f"    No physical copies found.")
                             libs_to_output = []

                # Case 2: Input best='BD', year='None'
                elif current_best == 'BD' and not target_year_specified:
                    logger.debug(f"  Case 2: best='BD', year='None'")
                    priority_bd_holders = priority_libs_set.intersection(bd_libs)
                    non_priority_bd_holders = bd_libs - priority_libs_set

                    if priority_bd_holders:
                         logger.debug(f"    Found BD in Priority: {priority_bd_holders}. Showing only these.")
                         libs_to_output = [lib for lib in library_display_order if lib in priority_bd_holders]
                    elif non_priority_bd_holders:
                         logger.debug(f"    Found BD only in Non-Priority: {non_priority_bd_holders}. Showing these.")
                         libs_to_output = [lib for lib in library_display_order if lib in non_priority_bd_holders]
                    else:
                         logger.debug(f"    No BD copies found (despite best='BD').")
                         libs_to_output = []

                # Case 3: Input best='BD', year=YYYY
                elif current_best == 'BD' and target_year_specified:
                    logger.debug(f"  Case 3: best='BD', year='{target_year}'")
                    priority_bd_year_match = priority_libs_set.intersection(bd_year_match_libs)
                    non_priority_bd_year_match = bd_year_match_libs - priority_libs_set

                    if priority_bd_year_match:
                        logger.debug(f"    Found matching BD year in Priority: {priority_bd_year_match}. Showing only these.")
                        libs_to_output = [lib for lib in library_display_order if lib in priority_bd_year_match]
                    elif non_priority_bd_year_match:
                        logger.debug(f"    Found matching BD year only in Non-Priority: {non_priority_bd_year_match}. Showing these.")
                        libs_to_output = [lib for lib in library_display_order if lib in non_priority_bd_year_match]
                    else:
                        logger.debug(f"    No matching BD year found.")
                        libs_to_output = []

                    # Add notes for BDs with wrong/no year
                    bd_wrong_year_libs = bd_libs - bd_year_match_libs # Libs with BD but not the target year
                    for lib in sorted(list(bd_wrong_year_libs)):
                         # Extract specific format string with year for this lib from original notes if possible
                         year_note = f"{lib} has BD (edition year mismatch/unspecified)" # Default note
                         for note in original_notes:
                              if note.startswith(f"{lib} has BD") and "mismatch" in note:
                                   year_note = note # Use the more specific note from spider
                                   break
                         if year_note not in notes_to_output:
                            notes_to_output.append(year_note)
                    if bd_wrong_year_libs: logger.debug(f"    Added notes for BD year mismatches: {notes_to_output}")

                # --- Determine Final Notes ---
                # Check if physical libraries are being output
                if not libs_to_output:
                    logger.debug(f"  No suitable physical libs found/shown for '{title}'. Checking for other notes.")
                    other_notes_found = []

                    # Requirement: If best='BD' but no BD was found, add notes for DVDs
                    if current_best == 'BD':
                        logger.debug(f"    Best was 'BD', adding notes for any DVDs found.")
                        for lib in sorted(list(dvd_libs)):
                             # Try to get specific DVD note from spider
                             dvd_note = f"{lib} has it on DVD" # Default
                             for note in original_notes:
                                  if note.startswith(dvd_note):
                                       dvd_note = note # Use spider's more specific note
                                       break
                             if dvd_note not in notes_to_output:
                                  notes_to_output.append(dvd_note)
                                  other_notes_found.append(dvd_note)

                    # Requirement: Include notes about non-physical media
                    # Consolidate streaming notes into sentences
                    logger.debug(f"    Checking for non-physical/streaming/possible notes.")
                    streaming_notes = {} # Key: Service, Value: set of library names
                    other_notes_to_keep = [] # Includes possible/general notes
                    # Define all_known_lib_names (e.g., from library_display_order)
                    all_known_lib_names = set(library_display_order) # Make sure this is defined

                    for note in original_notes:
                        # Regex to capture "Library Name has it on non-physical format: Service Name"
                        match = re.match(r"^\s*(.+?)\s+has it on non-physical format:\s*(.+?)\s*$", note, re.IGNORECASE)
                        is_possible_note = "(Possible):" in note
                        mentions_a_library = any((lib_name in note) for lib_name in all_known_lib_names if lib_name)

                        if match:
                             lib_name = match.group(1).strip()
                             service = match.group(2).strip()
                             # Only add if library name seems valid
                             if lib_name in all_known_lib_names:
                                 if service not in streaming_notes:
                                      streaming_notes[service] = set()
                                 streaming_notes[service].add(lib_name)
                             else: # Handle potential unknown library names mentioned
                                 logger.warning(f"'{title}': Found non-physical note mentioning unknown library '{lib_name}': '{note}'. Keeping as is.")
                                 if note not in other_notes_to_keep: other_notes_to_keep.append(note)
                        elif is_possible_note or not mentions_a_library:
                             # Keep 'possible' or general notes
                             if note not in other_notes_to_keep:
                                 other_notes_to_keep.append(note)
                        # else: Discard other specific notes when no physical shown

                    # Consolidate streaming notes into sentences
                    consolidated_streaming_notes = []
                    for service, libs in sorted(streaming_notes.items()): # Sort by service name
                        sorted_libs = sorted(list(libs)) # Sort libraries for consistent output
                        if len(sorted_libs) == 1:
                             consolidated_streaming_notes.append(f"{sorted_libs[0]} has it on {service}")
                        elif len(sorted_libs) == 2:
                             consolidated_streaming_notes.append(f"{sorted_libs[0]} and {sorted_libs[1]} have it on {service}")
                        elif len(sorted_libs) > 2:
                             consolidated_streaming_notes.append(f"{', '.join(sorted_libs[:-1])}, and {sorted_libs[-1]} have it on {service}")

                    # Add the consolidated and other kept notes to the final list
                    notes_to_output.extend(note for note in consolidated_streaming_notes if note not in notes_to_output)
                    notes_to_output.extend(note for note in other_notes_to_keep if note not in notes_to_output) # Handles Possible notes too

                    if consolidated_streaming_notes:
                        logger.debug(f"'{title}': Added consolidated streaming notes: {consolidated_streaming_notes}")
                        other_notes_found.extend(consolidated_streaming_notes) # Track added notes
                    if other_notes_to_keep:
                        logger.debug(f"'{title}': Kept other original notes (Possible/General): {other_notes_to_keep}")
                        other_notes_found.extend(other_notes_to_keep) # Track added notes
                    # <<< END: Inserted Original Streaming Consolidation Logic >>>

                    # Log all notes added when no physical libs were shown
                    if other_notes_found:
                         logger.debug(f"  Final notes added when no physical shown: {other_notes_found}")

                else:
                    # Physical libraries ARE being output.
                    # Only add "Possible" notes from original_notes in this case.
                    # (Year mismatch notes were already added in Case 3 if applicable)
                    logger.debug(f"  Physical libs found/shown for '{title}'. Filtering original notes for '(Possible):' only.")
                    for note in original_notes:
                        if "(Possible):" in note:
                             if note not in notes_to_output: # Avoid duplicates
                                  notes_to_output.append(note)
                                  logger.debug(f"  Kept original 'possible' note: '{note}'")

                logger.debug(f"'{title}': Final libs_to_output: {libs_to_output}")
                logger.debug(f"'{title}': Final notes_to_output: {notes_to_output}")

                # Append final results for this row
                final_libraries_col.append(libs_to_output)
                final_notes_col.append(notes_to_output)

            logger.info("Finished final filtering.")

            # Assign the final processed lists back to the DataFrame
            # Overwrite the original 'libraries' and 'notes' columns
            df_to_save['libraries'] = final_libraries_col
            df_to_save['notes'] = final_notes_col

            # --- Clean up intermediate columns ---
            columns_to_drop = ['bd_libraries', 'dvd_libraries', 'bd_year_match_libraries']
            # Check if original aggregation columns exist and drop them if they are different from the final ones
            # (They likely will be different after this processing)
            cols_to_drop_existing = [col for col in columns_to_drop if col in df_to_save.columns]
            if cols_to_drop_existing:
                 df_to_save = df_to_save.drop(columns=cols_to_drop_existing)
                 logger.debug(f"Removed intermediate columns: {cols_to_drop_existing}")

            # --- Convert list columns to strings BEFORE Saving ---
            # Keep 'possible' column aggregated by pipeline
            list_fields_to_convert = ['libraries', 'notes', 'possible']
            separators = {'libraries': ', ', 'notes': '. ', 'possible': '. '} # Adjust separators if needed

            for col in list_fields_to_convert:
                 if col in df_to_save.columns:
                      sep = separators.get(col, ', ')
                      try:
                           def list_to_string(data):
                               if isinstance(data, list):
                                   # Filter out empty strings/None before joining
                                   return sep.join(map(str, filter(None, data))) if data else ''
                               # Handle non-list data (e.g., from input)
                               return '' if pd.isna(data) or data is None else str(data)

                           df_to_save[col] = df_to_save[col].apply(list_to_string)
                           logger.debug(f"Converted list column '{col}' to string using separator '{sep}'.")
                      except Exception as e:
                           logger.error(f"Error converting list column '{col}' to string: {e}", exc_info=True)
                           final_status["success"] = False

            # --- Final Checks and Save ---
            if final_status["success"]:
                # Define final output columns in desired order
                output_columns = ['title', 'release_year', 'director', 'best', 'year', 'libraries', 'notes', 'possible']

                cols_present = [col for col in output_columns if col in df_to_save.columns]
                missing_output_cols = [col for col in output_columns if col not in df_to_save.columns]
                if missing_output_cols:
                    logger.warning(f"Expected output columns missing from final DataFrame: {missing_output_cols}")

                df_to_save = df_to_save[cols_present] # Reorder/select final columns

                logger.debug(f"Final DataFrame to save shape: {df_to_save.shape}")
                logger.debug(f"Final DataFrame to save (first 5 rows):\n{df_to_save.head().to_string()}")

                try:
                    logger.info(f"Ensuring final output directory exists: {output_path.parent}")
                    output_path.parent.mkdir(parents=True, exist_ok=True)
                    logger.info(f"Saving final DataFrame to {output_path}...")
                    df_to_save.to_excel(output_path, index=False, engine='openpyxl')
                    logger.info(f"Successfully saved final results to {output_path}")
                except Exception as e:
                    logger.error(f"Error saving final Excel file to {output_path}: {e}", exc_info=True)
                    final_status["success"] = False
            else:
                logger.warning("Skipping final save due to errors during processing.")

    except Exception as final_proc_err:
        logger.error(f"Error during final data processing/saving phase: {final_proc_err}", exc_info=True)
        final_status["success"] = False

    # ==================================================
    # === Final Cleanup                          ===
    # ==================================================
    logger.info(">>> Performing final cleanup...")
    try:
        # Clean up nodirector input file
        if nodirector_input_path.exists():
            try:
                nodirector_input_path.unlink()
                logger.info(f"Removed intermediate file: {nodirector_input_path}")
            except OSError as e:
                 logger.warning(f"Could not remove intermediate file {nodirector_input_path}: {e}")

    except Exception as cleanup_err:
        logger.error(f"Error during final cleanup phase: {cleanup_err}", exc_info=True)

    # --- Conclude ---
    logger.info(f"Crawl main concluding with status: {final_status}")
    defer.returnValue(final_status)

# --- Main Script Entry Point ---
def main():
    """Parses arguments and starts the crawl process."""
    parser = argparse.ArgumentParser(description='Search libraries and Blu-ray.com for movies.')
    parser.add_argument('--input', '-i', dest='input_file', default='movies.xlsx',
                        help='Initial input Excel file (default: movies.xlsx)')
    parser.add_argument('--output', '-o', dest='output_file', default='movies_updated.xlsx',
                        help='Final output Excel file (default: movies_updated.xlsx)')
    # Library Spider Flags
    parser.add_argument('--bibliocommons', '-b', action='store_true',
                        help='Run BiblioCommons spider ONLY')
    parser.add_argument('--aspen', action='store_true', help=argparse.SUPPRESS) # Hide if not used
    parser.add_argument('--encore', '-e', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--polaris', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--vega', action='store_true', help=argparse.SUPPRESS)
    # Add any others here when ready
    # Blu-ray Spider Flag
    parser.add_argument('--bluray', '-d', action='store_true',
                        help='Run Blu-ray.com spider ONLY (or as final step)')
    # Control Flags
    parser.add_argument('--all', '-a', action='store_true',
                        help='Run ALL library spiders sequentially (Pass 1 with director, Pass 2 without director if needed)')
    parser.add_argument('--verbose', '-v', action='store_true',
                        help='Enable DEBUG logging')

    args = parser.parse_args()

    # Configure root logger level based on verbose flag AFTER basicConfig setup
    log_level = logging.DEBUG if args.verbose else logging.INFO
    logging.getLogger().setLevel(log_level) # Set level for root logger and handlers
    logger.info(f"Log level set to: {logging.getLevelName(log_level)}")
    logger.info(f"Command line arguments received: {args}")

    # Use a mutable object (like a list) to store the result from the Deferred
    result_container = []

    # --- Start the Twisted reactor and run the main crawl logic ---
    d = crawl_main(args, parser)

    # Define function to get result and stop reactor
    def get_result_and_stop(result):
        # Store the result (could be success value or Failure)
        result_container.append(result)
        # Stop the reactor if it's running
        if reactor.running:
            logger.debug("Stopping Twisted reactor...")
            reactor.stop()
    # Add callback to stop reactor when crawl_main finishes or errors
    d.addBoth(get_result_and_stop)

    # Start the reactor (blocks until reactor.stop() is called)
    logger.info("Starting Twisted reactor...")
    try:
        # Run the reactor - this executes the crawl_main function via the Deferred
        reactor.run()
        logger.info("Twisted reactor stopped cleanly.")
    except Exception as reactor_e:
        logger.error(f"Reactor run failed unexpectedly: {reactor_e}", exc_info=True)
        # Ensure cleanup happens even if reactor fails mid-run
        # You might want more robust cleanup here if needed
        return 1 # Indicate failure

    # --- After reactor stops, process the result ---
    final_status = {}
    if not result_container:
        logger.error("Result container is empty. Crawl process might have been interrupted before completing.")
        final_status = {"success": False}
    else:
        # Get the result from the container (first element)
        crawl_result = result_container[0]
        # Check if the result indicates a Failure from the deferred
        if isinstance(crawl_result, defer.Failure): # Use defer.Failure directly
            logger.error(f"Crawling process ended with failure: {crawl_result.getTraceback()}")
            final_status = {"success": False}
        # Check if it's the expected dictionary status
        elif isinstance(crawl_result, dict) and 'success' in crawl_result:
            logger.info(f"Crawling process finished with status: {crawl_result}")
            final_status = crawl_result
        else:
            # Handle unexpected result type
            logger.error(f"Crawling process finished with unexpected result type: {type(crawl_result)}, value: {crawl_result}")
            final_status = {"success": False}

    # --- Final Logging based on overall status ---
    final_output_path_msg = Path(args.output_file).resolve()
    # Adjust message if bluray-only default output name was used
    is_library_run_requested_final = (args.bibliocommons or args.aspen or args.encore or
                                      args.polaris or args.vega or args.all) # Repeat check
    # Adjust final message path if default bluray output was used
    is_bluray_only_final = args.bluray and not is_library_run_requested_final
    is_output_default_final = args.output_file == parser.get_default('output_file')
    if is_bluray_only_final and is_output_default_final:
        final_output_path_msg = Path('bluray_run.xlsx').resolve()

    if final_status.get("success", False):
        logger.info(f"Script finished successfully. Final results should be in {final_output_path_msg}")
        return 0 # Exit code 0 for success
    else:
        logger.error(f"Script finished with errors. Check library_search.log. Results in {final_output_path_msg} may be incomplete or missing.")
        return 1 # Exit code 1 for failure

if __name__ == "__main__":
    # Get exit code from main function and exit script
    exit_code = main()
    logger.info(f"Script finished with exit code {exit_code}")
    sys.exit(exit_code)