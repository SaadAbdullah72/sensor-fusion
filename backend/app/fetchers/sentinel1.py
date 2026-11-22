#sentinel1.py
from app.fetchers.copernicus import bbox_to_polygon, CATALOG_URL
import requests


def search_products(bbox: str, start_date: str, end_date: str, product_type: str = "IW_GRDH_1S", top: int = 5):
    """
    Searches for Sentinel-1 SAR products.
    product_type: 'IW_GRDH_1S' (standard ground-range detected imagery, most common)
    """
    filter_query = (
        f"Collection/Name eq 'SENTINEL-1' and "
        f"Attributes/OData.CSC.StringAttribute/any(att:att/Name eq 'productType' and att/OData.CSC.StringAttribute/Value eq '{product_type}') and "
        f"OData.CSC.Intersects(area=geography'SRID=4326;POLYGON(({bbox_to_polygon(bbox)}))') and "
        f"ContentDate/Start gt {start_date}T00:00:00.000Z and "
        f"ContentDate/Start lt {end_date}T00:00:00.000Z"
    )
    params = {"$filter": filter_query, "$top": top, "$orderby": "ContentDate/Start desc"}
    response = requests.get(CATALOG_URL, params=params)
    response.raise_for_status()
    return response.json()["value"]