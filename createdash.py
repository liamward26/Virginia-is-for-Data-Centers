import requests
import pandas as pd
import re
import geopandas as gpd
import json 
import plotly.express as px
import dash
from dash import dcc, html, Input, Output

# get Virginia county data for mapping
url = "https://raw.githubusercontent.com/plotly/datasets/master/geojson-counties-fips.json"
geojson = requests.get(url).json()

va_geojson = {
    "type": "FeatureCollection",
    "features": [
        f for f in geojson["features"]
        if f["properties"]["STATE"] == "51"
    ]
}


#Population from census
url = "https://api.census.gov/data/2024/acs/acs5"

params = {
    "get": "NAME,B01003_001E",  # NAME + total population
    "for": "county:*",
    "in": "state:51"           # Virginia
}

response = requests.get(url, params=params)
response.raise_for_status()

data = response.json()
pop = pd.DataFrame(data[1:], columns=data[0])

pop["fips"] = pop["state"] + pop["county"] 

pop["B01003_001E"] = pop["B01003_001E"].astype(int)

population = pop[["fips", "NAME", "B01003_001E"]].rename(
    columns={"B01003_001E": "population"}
)

population.rename(columns={'fips': 'FIPS'}, inplace=True)

#areas of protected lands 
gdf = gpd.read_file("PADUS4_1_State_VA_GDB_KMZ/PADUS4_1_StateVA.gdb", layer="PADUS4_1Comb_DOD_Trib_NGP_Fee_Desig_Ease_State_VA")

counties = gpd.read_file("tl_2025_us_county/tl_2025_us_county.shp")
va = counties[counties["STATEFP"] == "51"]

padus = gdf.copy()
counties = va.copy()

padus = padus.to_crs(counties.crs)

padus_county = gpd.sjoin(padus, counties, how="left", predicate="intersects")

padus_county = padus_county.to_crs("EPSG:5070")  # Equal area
padus_county["protected_area_km2"] = padus_county.geometry.area / 1e6

protected_by_county = padus_county.groupby("GEOID")["protected_area_km2"].sum().reset_index()
protected_by_county.rename(columns={'GEOID': 'FIPS'}, inplace=True)


#Broadband Speeds
broadband = pd.read_csv("bdc_51_fixed_broadband_summary_by_geography_place_J25_03feb2026/bdc_51_fixed_broadband_summary_by_geography_place_J25_03feb2026.csv")

speed_cols = [
    'speed_02_02', 'speed_10_1', 'speed_25_3',
    'speed_100_20', 'speed_250_25', 'speed_1000_100']

speed_mbps = {
    'speed_02_02': 2,
    'speed_10_1': 10,
    'speed_25_3': 25,
    'speed_100_20': 100,
    'speed_250_25': 250,
    'speed_1000_100': 1000}

for col in speed_cols:
    broadband[col + '_mbps'] = broadband[col] * speed_mbps[col]

broadband['avg_speed_mbps'] = broadband[[col + '_mbps' for col in speed_cols]].sum(axis=1)

broadband['geography_id'] = broadband['geography_id'].astype(str).str[:5]

county_avg_speed = broadband.groupby('geography_id')['avg_speed_mbps'].mean().reset_index()

county_avg_speed.rename(columns={'geography_id': 'FIPS'}, inplace=True)

#Energy burden as % income 
eng_burden = pd.read_csv("LEAD Tool Data Counties (Feb 4, 2026 6_54pm).csv")

burden_data = eng_burden[['Geography ID', 'Energy Burden (% income)']]
burden_data.rename(columns={'Geography ID': 'FIPS'}, inplace=True)

burden_data["FIPS"] = burden_data["FIPS"].astype(str)

poverty = pd.read_csv("pop_pov(2).csv")

poverty["FIPS"] = poverty["state"].astype(str) + poverty["county"].astype(str)
poverty_exp = poverty[["FIPS", "pct_households_poverty"]]

water = pd.read_csv("water_stress_scores.csv")

water["FIPS"] = ("51" + water["location_name"].astype(str).str.zfill(3))
water_exp = water[["FIPS", "bws_score"]]

#Combine all data into one dataframe 
combined = pd.merge(population, protected_by_county, on="FIPS", how="left")
combined = pd.merge(combined, county_avg_speed, on="FIPS", how="left")
combined = pd.merge(combined, burden_data, on="FIPS", how="left")
combined = pd.merge(combined, poverty_exp, on="FIPS", how="left")
combined = pd.merge(combined, water_exp, on="FIPS", how="left")

combined = combined.fillna(0)

app = dash.Dash(__name__)

app.layout = html.Div(
    style={"maxWidth": "1100px", "margin": "auto"},
    children=[

        html.H3("County Data Center Viability Score"),

        html.Label("Population weight"),
        dcc.Slider(id="pop_w", min=0, max=1, step=0.05, value=0.25),

        html.Label("Protected land weight"),
        dcc.Slider(id="land_w", min=0, max=1, step=0.05, value=0.1),

        html.Label("Broadband speed weight"),
        dcc.Slider(id="bb_w", min=0, max=1, step=0.05, value=0.5),

        html.Label("Energy burden weight"),
        dcc.Slider(id="energy_w", min=0, max=1, step=0.05, value=1),

        html.Label("Poverty Percent weight"),
        dcc.Slider(id="pov_w", min=0, max=1, step=0.05, value=1),

        html.Label("Water Stress weight"),
        dcc.Slider(id="wst_w", min=0, max=1, step=0.05, value=1),

        dcc.Graph(id="map")
    ]
)

@app.callback(
    Output("map", "figure"),
    Input("pop_w", "value"),
    Input("land_w", "value"),
    Input("bb_w", "value"),
    Input("energy_w", "value"),
    Input("pov_w", "value"),
    Input("wst_w", "value"),
)
def update_map(pop_w, land_w, bb_w, energy_w, pov_w, wst_w):

    df = combined.copy()

    #normalize weights
    total = pop_w + land_w + bb_w + energy_w + pov_w + wst_w
    if total == 0:
        total = 1

    pop_w, land_w, bb_w, energy_w, pov_w, wst_w = (
        pop_w / total,
        land_w / total,
        bb_w / total,
        energy_w / total,
        pov_w / total,
        wst_w / total,  
    )

    df["score"] = (
        pop_w * (-df["population"]) +
        land_w * (-df["protected_area_km2"]) +
        bb_w * df["avg_speed_mbps"] +
        energy_w * (-df["Energy Burden (% income)"]) +
        pov_w * (-df["pct_households_poverty"]) +
        wst_w * df["bws_score"]
    )

    def min_max_normalize(series):
        if series.max() == series.min():
            return series  
        return (series - series.min()) / (series.max() - series.min())
    df["score"] = min_max_normalize(df["score"])

    fig = px.choropleth(
        df,
        geojson=va_geojson,
        locations="FIPS",
        color="score",
        color_continuous_scale="Viridis",
        hover_name="NAME",
        scope="usa",
    )

    fig.update_geos(
        visible=False,
        fitbounds="locations"
    )

    fig.update_layout(
        title="Counties by Data Center Viability Score",
        margin={"r":0,"t":30,"l":0,"b":0}
    )

    return fig


if __name__ == "__main__":
    app.run(debug=True)
