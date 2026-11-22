#sentinel2.py
from app.fetchers.copernicus import get_access_token, bbox_to_polygon, CATALOG_URL
import requests


def search_products(bbox: str, start_date: str, end_date: str, max_cloud_cover: int = 20, top: int = 5):
    """Searches for Sentinel-2 L2A products."""
    filter_query = (
        f"Collection/Name eq 'SENTINEL-2' and "
        f"Attributes/OData.CSC.StringAttribute/any(att:att/Name eq 'productType' and att/OData.CSC.StringAttribute/Value eq 'S2MSI2A') and "
        f"OData.CSC.Intersects(area=geography'SRID=4326;POLYGON(({bbox_to_polygon(bbox)}))') and "
        f"ContentDate/Start gt {start_date}T00:00:00.000Z and "
        f"ContentDate/Start lt {end_date}T00:00:00.000Z and "
        f"Attributes/OData.CSC.DoubleAttribute/any(att:att/Name eq 'cloudCover' and att/OData.CSC.DoubleAttribute/Value lt {max_cloud_cover})"
    )
    params = {"$filter": filter_query, "$top": top, "$orderby": "ContentDate/Start desc"}
    response = requests.get(CATALOG_URL, params=params)
    response.raise_for_status()
    return response.json()["value"]