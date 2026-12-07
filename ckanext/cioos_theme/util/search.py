# original found at https://github.com/GSA/ckanext-geodatagov/blob/fcc67b131da102d5b4612e6ad8225ebe17b9548e/ckanext/geodatagov/search.py


import logging

from ckan.common import config

# from ckan.lib.search.common import make_connection
# from ckan.lib.search.query import SearchQuery
from ckan.lib.search import PackageSearchQuery, make_connection  # , SolrSettings

log = logging.getLogger(__name__)


def _all_datasets():
    """Solr params matching every active dataset of this site.

    defType is set explicitly: the /select handler defaults to edismax, which
    does not read q as a match-all query.
    """
    return {
        "q": "*:*",
        "defType": "lucene",
        "fq": '+site_id:"%s" +state:active -type:harvest' % config.get("ckan.site_id"),
    }


class GeoPackageSearchQuery(PackageSearchQuery):
    def get_count(self):
        """
        Return the count of all indexed packages.
        """
        conn = make_connection()

        try:
            data = conn.search(**_all_datasets(), rows=0)
        except Exception as e:
            error = f"Error in GeoPackageSearchQuery.get_count: {e}"
            log.error(error)
            print(error)

        return data.hits

    def get_paginated_entity_name_modtime(self, max_results=1000, start=0):
        """
        Return a list of the name and metadata_modified s of indexed packages.
        """
        conn = make_connection()
        try:
            data = conn.search(
                **_all_datasets(),
                rows=max_results,
                fields="name,metadata_modified",
                start=start,
                sort="metadata_created asc",
            )
        except Exception as e:
            error = f"Error in GeoPackageSearchQuery.get_paginated_entity_name_modtime: {e}"
            log.error(error)
            print(error)

        return [
            {"name": r.get("name"), "metadata_modified": r.get("metadata_modified")}
            for r in data.docs
        ]
