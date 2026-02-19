import scrapy
import re
from .base_spider import BaseLibrarySpider
from library_search.utils import prepare_title, extract_author_lastname, get_library_configs
from library_search.items import MovieItem


class EncoreSpider(BaseLibrarySpider):
    """
    Spider for searching Encore library websites
    """
    name = 'encore'
    
    def __init__(self, *args, **kwargs):
        super(EncoreSpider, self).__init__(*args, **kwargs)
        self.library_configs = [
            config for config in get_library_configs() 
            if config['type'] == 'encore'
        ]
    
    def create_search_request(self, row, index):
        """Create search requests for all Encore libraries"""
        # Get movie details
        title = str(row['title'])
        director = row['director']
        director_lastname = extract_author_lastname(director)
        
        # Skip if no Encore libraries configured
        if not self.library_configs:
            self.logger.warning("No Encore libraries configured, skipping")
            return None
            
        # Start with first library
        library = self.library_configs[0]
        
        # Create search URL
        url_title, real_title, _, _, _, _ = prepare_title(title)
        url_title = url_title.replace('/', 'Lw%3D%3D')  # Encode slashes for Encore
        url = f"{library['search_url']['start']}{url_title} {director_lastname}{library['search_url']['add']}"
        
        # Create request with metadata
        return scrapy.Request(
            url=url,
            callback=self.parse_search_results,
            meta={
                'movie': dict(row),
                'movie_index': index,
                'library_index': 0,
                'search_again': False,
                'library_config': library,
                'real_title': real_title,
                'director': director,
                'director_lastname': director_lastname,
                'use_selenium': True
            },
            errback=self.handle_error,
            # Encore sites need JavaScript rendering
        )
    
    def parse_search_results(self, response):
        """Parse search results page"""
        # Extract metadata
        meta = response.meta
        movie = meta['movie']
        library_config = meta['library_config']
        real_title = meta['real_title']
        director = meta['director']
        director_lastname = meta['director_lastname']
        search_again = meta['search_again']
        
        # Create movie item if first search
        if meta['library_index'] == 0 and not search_again:
            movie_item = MovieItem(
                title=movie['title'],
                director=director,
                year=movie.get('year', 'None'),
                best=movie.get('best', 'None'),
                libraries=[],
                notes=[],
                possible=[]
            )
        else:
            movie_item = response.meta.get('movie_item', MovieItem(
                title=movie['title'],
                director=director,
                year=movie.get('year', 'None'),
                best=movie.get('best', 'None'),
                libraries=[],
                notes=[],
                possible=[]
            ))
        
        # Check for no results
        no_results_xpath = f"//*[contains(text(), 'No catalog results')]"
        no_results = response.xpath(no_results_xpath)
        
        if no_results:
            self.logger.info(f"No results found in {library_config['name']} for {movie['title']}")
            
            if not search_again:
                # Try searching again without director
                url_title, _, _, _, _, _ = prepare_title(movie['title'])
                url_title = url_title.replace('/', 'Lw%3D%3D')
                url = f"{library_config['search_url']['start']}{url_title}{library_config['search_url']['add']}"
                
                yield scrapy.Request(
                    url=url,
                    callback=self.parse_search_results,
                    meta={
                        'movie': movie,
                        'movie_index': meta['movie_index'],
                        'library_index': meta['library_index'],
                        'search_again': True,
                        'library_config': library_config,
                        'real_title': real_title,
                        'director': director,
                        'director_lastname': director_lastname,
                        'movie_item': movie_item,
                        'use_selenium': True
                    },
                    errback=self.handle_error
                )
            else:
                # Move to the next library or check blu-ray.com
                yield self.try_next_library(meta, movie_item)
                
            return
        
        # Process search results
        items = response.css(f"div.{library_config['item']['class']}")
        self.logger.info(f"Found {len(items)} items in {library_config['name']} for {movie['title']}")
        
        for i, item in enumerate(items):
            # Extract title information
            item_title = item.css(f"span.{library_config['title_class']}::text").get()
            item_title = item_title.strip().lower() if item_title else ""
            
            # Extract additional info
            info = item_title
            title_parts = item_title.split(' / ')
            if len(title_parts) > 1:
                item_title = title_parts[0]
                info = ' / '.join(title_parts[1:])
            
            # Get link to details page
            href = item.css(f"a[class*='{library_config['link']['class']}']::attr(href)").get()
            if not href:
                continue
                
            detail_url = f"{library_config['url']}{href}"
            
            # Extract format information
            format_id = f"mediaTypeInsertComponent{'_' + str(i-1) if i > 0 else ''}"
            format_element = item.css(f"span.itemMediaDescription[id='{format_id}']::text").get()
            
            year_id = f"searchResultPubYearInsertComponent{'_' + str(i-1) if i > 0 else ''}"
            year_element = item.css(f"span.itemMediaYear[id='{year_id}']::text").get()
            
            format_text = ""
            if format_element:
                if format_element == 'Blu-ray Disc' and year_element:
                    format_text = f"{format_element} {year_element}"
                elif format_element == 'Blu-ray Disc':
                    format_text = f"{format_element} no year"
                else:
                    format_text = format_element
            
            # Create request for details page
            yield scrapy.Request(
                url=detail_url,
                callback=self.parse_details,
                meta={
                    'movie': movie,
                    'movie_index': meta['movie_index'],
                    'library_index': meta['library_index'],
                    'library_config': library_config,
                    'real_title': real_title,
                    'director': director,
                    'director_lastname': director_lastname,
                    'item_title': item_title,
                    'info': info,
                    'format': format_text,
                    'movie_item': movie_item,
                    'use_selenium': True
                },
                errback=self.handle_error
            )
    
    def parse_details(self, response):
        """Parse library item details page"""
        meta = response.meta
        movie = meta['movie']
        library_config = meta['library_config']
        movie_item = meta['movie_item']
        item_title = meta['item_title']
        info = meta['info']
        format_text = meta['format']
        
        # Process the detail page to extract additional information
        url_title, real_title, short_title, main_title, short_main_title, subtitle = prepare_title(movie['title'])
        
        # Parse sections from detail page
        added_entry = False
        added_names = []
        add_title = False
        added_titles = []
        other_title = False
        other_titles = []
        contents = False
        content_text = []
        
        # Find section labels
        label_elements = response.css('td.bibInfoLabel')
        
        for label in label_elements:
            label_text = label.css('::text').get('')
            
            if 'Added Entry' in label_text:
                added_entry = True
                data_td = label.xpath('following-sibling::td[1]')
                entries = data_td.css('div.recordDetailValue::text').getall()
                for entry in entries:
                    name_parts = entry.split(',')
                    if name_parts:
                        added_names.append(name_parts[0].strip())
            
            elif 'Added Title' in label_text:
                add_title = True
                data_td = label.xpath('following-sibling::td[1]')
                titles = data_td.css('div.recordDetailValue::text').getall()
                for title in titles:
                    added_titles.append(title.replace('(Motion picture)', '').strip())
            
            elif 'Other Title' in label_text:
                other_title = True
                data_td = label.xpath('following-sibling::td[1]')
                titles = data_td.css('div.recordDetailValue::text').getall()
                for title in titles:
                    other_titles.append(title.replace('(Motion picture)', '').strip())
            
            elif 'Contents' in label_text:
                contents = True
                data_td = label.xpath('following-sibling::td[1]')
                content_entries = data_td.css('div.recordDetailValue::text').getall()
                for entry in content_entries:
                    content_text.append(entry.strip())
        
        # Determine if this is a match
        add_it = False
        maybe = False
        
        # Check if director matches
        if meta['director_lastname'].lower() in info.lower():
            # Case 1: Direct title match
            if real_title == item_title or short_title == item_title:
                add_it = True
            # Case 2: Title is contained in item title
            elif (real_title in item_title or short_title in item_title) and not add_it:
                maybe = True
            # Case 3: Main title and subtitle match parts of item title
            elif main_title != real_title:
                if (main_title in item_title or short_main_title in item_title) and subtitle in item_title:
                    add_it = True
            # Case 4: Check added titles
            elif add_title:
                for a_title in added_titles:
                    if real_title == a_title.lower() or short_title == a_title.lower():
                        add_it = True
                        break
                    elif main_title != real_title:
                        if (main_title in a_title.lower() or short_main_title in a_title.lower()) and subtitle in a_title.lower():
                            add_it = True
                            break
            # Case 5: Check other titles
            elif other_title:
                for o_title in other_titles:
                    if real_title == o_title.lower() or short_title == o_title.lower():
                        add_it = True
                        break
                    elif main_title != real_title:
                        if (main_title in o_title.lower() or short_main_title in o_title.lower()) and subtitle in o_title.lower():
                            add_it = True
                            break
            # Case 6: Check contents
            elif contents:
                content_joined = ' '.join(content_text).lower()
                if real_title in content_joined or short_title in content_joined:
                    add_it = True
        # Case 7: Check added entries for director
        elif added_entry:
            for name in added_names:
                if meta['director_lastname'] == name:
                    if real_title == item_title or short_title == item_title:
                        add_it = True
                        break
                    # Check added titles
                    elif add_title:
                        for a_title in added_titles:
                            if real_title == a_title.lower() or short_title == a_title.lower():
                                add_it = True
                                break
                            elif main_title != real_title:
                                if (main_title in a_title.lower() or short_main_title in a_title.lower()) and subtitle in a_title.lower():
                                    add_it = True
                                    break
                    # Check other titles
                    elif other_title:
                        for o_title in other_titles:
                            if real_title == o_title.lower() or short_title == o_title.lower():
                                add_it = True
                                break
                            elif main_title != real_title:
                                if (main_title in o_title.lower() or short_main_title in o_title.lower()) and subtitle in o_title.lower():
                                    add_it = True
                                    break
                    # Check contents
                    elif contents:
                        content_joined = ' '.join(content_text).lower()
                        if real_title in content_joined or short_title in content_joined:
                            add_it = True
        
        # If uncertain match
        if maybe and not add_it:
            movie_item['possible'].append(f"{library_config['name']} has {item_title} on {format_text}")
        
        # If definite match
        if add_it:
            best = movie_item['best']
            year = movie_item['year']
            found_bd = False
            
            # Check if it's the best format
            if best == 'None':
                if 'Blu-ray Disc' in format_text:
                    best = 'BD'
                    found_bd = True
                    movie_item['libraries'] = [library_config['name']]
                    movie_item['notes'] = ['Found it on BD.']
                elif 'DVD' in format_text:
                    if library_config['name'] not in movie_item['libraries']:
                        movie_item['libraries'].append(library_config['name'])
                    movie_item['notes'].append(f"{library_config['name']} has it on {format_text}")
                else:
                    movie_item['notes'].append(f"{library_config['name']} has it on {format_text}")
            elif best == 'BD':
                if 'Blu-ray Disc' in format_text:
                    if year == 'None':
                        if library_config['name'] not in movie_item['libraries']:
                            movie_item['libraries'].append(library_config['name'])
                    else:
                        if year in format_text:
                            if library_config['name'] not in movie_item['libraries']:
                                movie_item['libraries'].append(library_config['name'])
                        else:
                            movie_item['notes'].append(f"{library_config['name']} has it on {format_text}")
                else:
                    movie_item['notes'].append(f"{library_config['name']} has it on {format_text}")
            
            # Update best format
            movie_item['best'] = best
        
        # Try next library
        yield self.try_next_library(meta, movie_item)
    
    def try_next_library(self, meta, movie_item):
        """Try the next library in the list"""
        library_index = meta['library_index'] + 1
        
        # Check if we have more libraries to try
        if library_index < len(self.library_configs):
            library_config = self.library_configs[library_index]
            
            # Create search URL for next library
            url_title, _, _, _, _, _ = prepare_title(movie_item['title'])
            url_title = url_title.replace('/', 'Lw%3D%3D')
            url = f"{library_config['search_url']['start']}{url_title} {meta['director_lastname']}{library_config['search_url']['add']}"
            
            return scrapy.Request(
                url=url,
                callback=self.parse_search_results,
                meta={
                    'movie': meta['movie'],
                    'movie_index': meta['movie_index'],
                    'library_index': library_index,
                    'search_again': False,
                    'library_config': library_config,
                    'real_title': meta['real_title'],
                    'director': meta['director'],
                    'director_lastname': meta['director_lastname'],
                    'movie_item': movie_item,
                    'use_selenium': True
                },
                errback=self.handle_error
            )
        else:
            # No more libraries to try, process BluRay.com data
            return self.check_bluray_dot_com(meta, movie_item)
    
    def check_bluray_dot_com(self, meta, movie_item):
        """Check Blu-ray.com for physical format availability"""
        # Create URL for Blu-ray.com search
        title = movie_item['title'].replace("'", "'").replace("'", "'")
        query = title.replace("'", '%27').replace('!', '%21').replace('?', '%3').replace(':', '%3A')
        url = f'https://www.blu-ray.com/search/?quicksearch=1&quicksearch_country=US&quicksearch_keyword={query}&section=theatrical'
        
        return scrapy.Request(
            url=url,
            callback=self.parse_bluray_results,
            meta={
                'movie_item': movie_item,
                'year': movie_item['year'],
                'use_selenium': True
            },
            errback=self.handle_error
        )
    
    def parse_bluray_results(self, response):
        """Parse Blu-ray.com search results"""
        movie_item = response.meta['movie_item']
        year = response.meta['year']
        
        # Check for no results
        if 'Sorry, your search for' in response.text:
            movie_item['format'] = 'Not found'
            return movie_item
        
        # Try to find the right movie
        product_id = None
        
        # Search for movie with matching year
        product_link = response.css(f'a[alt="{movie_item["title"]} ({year})"]::attr(data-globalproductid)').get()
        if product_link:
            product_id = product_link
        else:
            # Check for canonical link (direct hit)
            canonical = response.css('link[rel="canonical"]::attr(href)').get()
            if canonical:
                match = re.search(r'\d+/$', canonical)
                if match:
                    product_id = match.group().rstrip('/')
        
        if product_id:
            # Request release information
            url = f'https://www.blu-ray.com/products/menu_ajax.php?p={product_id}&c=20&action=showreleases'
            return scrapy.Request(
                url=url,
                callback=self.parse_bluray_releases,
                meta={'movie_item': movie_item},
                errback=self.handle_error
            )
        else:
            movie_item['format'] = 'Not found'
            return movie_item
    
    def parse_bluray_releases(self, response):
        """Parse Blu-ray.com release information"""
        movie_item = response.meta['movie_item']
        
        # Check for releases
        blocks = response.css('div[style="display: inline-block"]')
        
        if not blocks:
            movie_item['format'] = 'No physical releases'
            return movie_item
        
        # Look for release formats
        formats = []
        
        for block in blocks:
            # Extract format text
            format_text = block.xpath('following-sibling::text()[1]').get()
            if format_text:
                if '4K' in format_text:
                    formats.append('4K')
                elif 'Blu-ray' in format_text:
                    formats.append('BD')
                elif 'DVD' in format_text:
                    formats.append('DVD')
        
        # Set format based on priority
        if '4K' in formats:
            movie_item['format'] = '4K'
        elif 'BD' in formats:
            movie_item['format'] = 'BD'
        elif 'DVD' in formats:
            movie_item['format'] = 'DVD'
        else:
            movie_item['format'] = 'No physical releases'
        
        return movie_item
    
    def handle_error(self, failure):
        """Handle request errors"""
        self.logger.error(f"Error: {failure.value}")
        
        # Extract metadata from the failed request
        request = failure.request
        meta = request.meta
        
        # Try next library if possible
        if 'library_index' in meta and 'movie_item' in meta:
            return self.try_next_library(meta, meta['movie_item'])
        
        # Otherwise, return partial item if we have it
        if 'movie_item' in meta:
            return meta['movie_item']