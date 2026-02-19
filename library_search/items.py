import scrapy


class MovieItem(scrapy.Item):
    """
    Item representing a movie and its availability in libraries
    """
    # Movie information
    title = scrapy.Field()
    release_year = scrapy.Field()  # Release year of the movie
    director = scrapy.Field()
    best = scrapy.Field()  # Preferred format (BD, DVD, None)
    year = scrapy.Field()  # Year identifying desired BD edition
    
    # Library information
    libraries = scrapy.Field()  # List of libraries where the movie is available
    notes = scrapy.Field()      # Additional information about availability
    possible = scrapy.Field()   # Possible matches that need verification

    # --- Temporary fields used during processing ---
    # Set by spider for ONE library result, read by pipeline
    formats_found = scrapy.Field(default=[])       # Formats ('BD', 'DVD') found for this specific item yield
    year_match_status = scrapy.Field(default=None) # True/False if target BD year checked, None otherwise

class BlurayMetaItem(scrapy.Item):
    title = scrapy.Field()          # From input
    release_year = scrapy.Field()   # From input
    status = scrapy.Field()         # e.g., "OK", "Not Found", "No Physical", "Error"
    has_4k = scrapy.Field()         # Boolean
    bd_release_count = scrapy.Field() # Integer (count of BD releases listed)
    has_dvd = scrapy.Field()        # Boolean