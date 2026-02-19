import scrapy
import pandas as pd
from scrapy.exceptions import CloseSpider
from library_search.items import MovieItem


class BaseLibrarySpider(scrapy.Spider):
    """
    Base spider class for library searches
    """
    
    def __init__(self, input_file='movies.xlsx', *args, **kwargs):
        super(BaseLibrarySpider, self).__init__(*args, **kwargs)
        self.input_file = input_file
    
    def start_requests(self):
        """
        Load movies from Excel file and start search requests
        """
        try:
            # Load movie data from Excel
            self.movies_df = pd.read_excel(self.input_file)
            self.logger.info(f"Loaded {len(self.movies_df)} movies from {self.input_file}")
            
            # For each movie, create a request
            for index, row in self.movies_df.iterrows():
                yield self.create_search_request(row, index)
                
        except Exception as e:
            self.logger.error(f"Error loading movie data: {e}")
            raise CloseSpider(f"Failed to load movie data: {e}")
    
    def create_search_request(self, row, index):
        """
        Create a search request for a movie
        
        Args:
            row: DataFrame row with movie data
            index: Row index for later reference
            
        Returns:
            scrapy.Request: The search request
        """
        # Extract movie data
        title = str(row['title'])
        release_year = str(row['release_year'])
        director = row['director']
        best = row.get('best', 'None')
        year = str(row['year'])
        
        # Create movie item
        movie = MovieItem(
            title=title,
            release_year=release_year,
            director=director,
            best=best,
            year=year,
            libraries=[],
            notes=[],
            possible=[]
        )
        
        # Create request
        # Must be implemented by subclasses
        raise NotImplementedError("Subclasses must implement create_search_request()")
    
    def parse(self, response):
        """
        Process search response
        
        Args:
            response: Scrapy response object
            
        Returns:
            Generator yielding items or requests
        """
        # Must be implemented by subclasses
        raise NotImplementedError("Subclasses must implement parse()")