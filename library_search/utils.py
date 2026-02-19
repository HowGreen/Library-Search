import re
import urllib.parse


def prepare_title(title):
    """
    Process a title to handle special characters and extract components.
    Handles subtitles (: , part , chapter) and parenthetical content.

    Args:
        title: The movie title to process

    Returns:
        tuple: (url_title, real_title, short_title, main_title, short_main_title, subtitle)
               Components are lowercased.
    """
    # --- 1. Initial Processing & Preservation ---
    # Ensure input is a string, handle None/NaN if necessary (basic handling shown)
    if title is None:
        title = ""
    
    # Convert to lowercase and normalize common apostrophe variations
    processed_title = str(title).lower().replace("’", "'").replace("‘", "'")
    real_title = processed_title # Keep the full original lowercase title

    # --- 2. URL Encoding ---    
    # Create a URL-safe version of the *full* original title for query parameters.
    # quote_plus handles spaces (as '+') and other special characters (%encoding).
    url_title = urllib.parse.quote_plus(real_title)
    
    # --- 3. Initialize Components ---
    # Start with main_title as the full title; it will be trimmed if needed.
    main_title = real_title
    # Initialize short versions based on their respective base titles. These might be updated later if articles are removed.
    short_title = real_title
    short_main_title = main_title # Initialize based on main_title for clarity
    subtitle = None
    
    # --- 4. Extract Subtitle (if present) ---
    # Check for common subtitle separators.
    subtitle_match = re.search(r'[:]\s*(.+)|,\s*part\s+(.+)|,\s*chapter\s+(.+)', main_title, re.IGNORECASE)
    if subtitle_match:
        if subtitle_match.group(1):
            subtitle = subtitle_match.group(1).strip()
        elif subtitle_match.group(2):
            subtitle = f"part {subtitle_match.group(2).strip()}"
        elif subtitle_match.group(3):
            subtitle = f"chapter {subtitle_match.group(3).strip()}"
        main_title = main_title[:subtitle_match.start()].strip()
        short_main_title = main_title # Reset short_main_title based on the now potentially shorter main_title
    
    # --- 5. Remove Parenthetical Content from main_title (ONLY if no standard subtitle found) ---
    if subtitle is None:
        paren_match = re.search(r'\s*\((.+)\)\s*$', main_title)
        if paren_match:
            subtitle = paren_match.group(1).strip()
            main_title = main_title[:paren_match.start()].strip()
            short_main_title = main_title
    
    # --- 6. Handle Leading Articles ---
    articles = ['the ', 'a ', 'an ', 'un ', 'une ', 'le ', 'la ', 'les ', "l\'"]
    short_title = real_title
    # Calculate short_title (article removed from *original* real_title)
    for article in articles:
        if real_title.startswith(article):
            # Remove the article and space from the beginning of real_title
            short_title = real_title[len(article):]
            break
    
    # Calculate short_main_title (article removed from the *final* main_title). This uses the main_title potentially shortened by subtitle/parenthesis removal.
    short_main_title = main_title
    for article in articles:
        if main_title.startswith(article):
            # Remove the article and space from the beginning of main_title
            short_main_title = main_title[len(article):]
            break
            # If subtitle was found, we want to ensure that we don't remove it from short_main_title.
            # We only want to remove the article from the main title.
    
    # --- 7. Return all components ---
    if subtitle == "": subtitle = None
    return (url_title, real_title, short_title, main_title, short_main_title, subtitle)


def get_library_configs():
    """
    Define the configuration for each library system.
    
    Returns:
        list: List of library configuration dictionaries
    """
    return [
        {
            'name': 'Palo Alto',
            'url': 'https://paloalto.bibliocommons.com',
            'search_url': {'start': None, 'add': 'VIDEO_DOWNLOAD%7CBLURAY%7CDVD'},
            'no_results': {'name': 'div', 'class': 'cp-empty-search-result'},
            'item': {'element': 'li', 'class': 'cp-search-result-item'},
            'link': {'class': 'data-key', 'value': 'bib-image-link'},
            'title_class': 'title-content',
            'format_path': {'class': 'cp-format-indicator', 'id': 'data-test-id', 'name': 'format-indicator'},
            'type': 'bibliocommons'
        },
        {
            'name': 'Peninsula',
            'url': 'https://menlopark.bibliocommons.com',
            'search_url': {'start': None, 'add': 'DVD%7CBLURAY%7CVIDEO_ONLINE'},
            'no_results': {'name': 'div', 'class': 'cp-empty-search-result'},
            'item': {'element': 'li', 'class': 'cp-search-result-item'},
            'link': {'class': 'data-key', 'value': 'bib-image-link'},
            'title_class': 'title-content',
            'format_path': {'class': 'cp-format-indicator', 'id': 'data-test-id', 'name': 'format-indicator'},
            'type': 'bibliocommons'
        },
        {
            'name': 'Santa Clara',
            'url': 'https://sccl.bibliocommons.com',
            'search_url': {'start': None, 'add': 'DVD|BLURAY|VIDEO_ONLINE'},
            'no_results': {'name': 'div', 'class': 'cp-empty-search-result'},
            'item': {'element': 'li', 'class': 'cp-search-result-item'},
            'link': {'class': 'data-key', 'value': 'bib-image-link'},
            'title_class': 'title-content',
            'format_path': {'class': 'cp-format-indicator', 'id': 'data-test-id', 'name': 'format-indicator'},
            'type': 'bibliocommons'
        },
        {
            'name': 'San Francisco',
            'url': 'https://sfpl.bibliocommons.com',
            'search_url': {'start': None, 'add': 'DVD|BLURAY|VIDEO_DOWNLOAD'},
            'no_results': {'name': 'div', 'class': 'cp-empty-search-result'},
            'item': {'element': 'li', 'class': 'cp-search-result-item'},
            'link': {'class': 'data-key', 'value': 'bib-image-link'},
            'title_class': 'title-content',
            'format_path': {'class': 'cp-format-indicator', 'id': 'data-test-id', 'name': 'format-indicator'},
            'type': 'bibliocommons'
        },
        {
            'name': 'Sunnyvale',
            'url': 'https://sunnyvale.bibliocommons.com',
            'search_url': {'start': None, 'add': 'BLURAY|DVD'},
            'no_results': {'name': 'div', 'class': 'cp-empty-search-result'},
            'item': {'element': 'li', 'class': 'cp-search-result-item'},
            'link': {'class': 'data-key', 'value': 'bib-image-link'},
            'title_class': 'title-content',
            'format_path': {'class': 'cp-format-indicator', 'id': 'data-test-id', 'name': 'format-indicator'},
            'type': 'bibliocommons'
        },
        {
            'name': 'San Jose',
            'url': 'https://sjpl.bibliocommons.com',
            'search_url': {'start': None, 'add': 'DVD|BLURAY'},
            'no_results': {'name': 'div', 'class': 'cp-empty-search-result'},
            'item': {'element': 'li', 'class': 'cp-search-result-item'},
            'link': {'class': 'data-key', 'value': 'bib-image-link'},
            'title_class': 'title-content',
            'format_path': {'class': 'cp-format-indicator', 'id': 'data-test-id', 'name': 'format-indicator'},
            'type': 'bibliocommons'
        }
    ]


def get_priority_libraries():
    """Return the list of priority libraries to check first"""
    return ['Palo Alto', 'Peninsula', 'Santa Clara']


def extract_author_lastname(director):
    if director is None or not isinstance(director, str):
        return "" # Handle None or non-string input
    director = director.strip()
    if not director:
        return "" # Handle empty string input
    try:
        # User's confirmed one-line logic:
        lastname = ','.join(director.split(', ')[::-1]).rsplit(' ', 1)[-1].strip()
    except IndexError:
        # This might happen if the calculated part has no space (e.g., "Madonna")
        # Fallback: just return the part before the first comma or the whole string if no space found
        lastname = director.split(', ')[0].strip() # Return the whole first part if no space after reversal/split logic fails
    return lastname
