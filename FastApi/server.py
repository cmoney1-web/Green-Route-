import math
import json
import csv
import os
import httpx
from pathlib import Path
from dotenv import load_dotenv
from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi import FastAPI
from fastapi.responses import JSONResponse

# TODO: learn what httpx does in
# TODO: add a calorie calculator for the walking too

app = FastAPI()

# Find the JSON files beside this Python file.
data_folder = Path(__file__).resolve().parent / "data"

with open(
    data_folder / "emission-factors.json",
    "r",
) as file:
    data = json.load(file)


transport_stops = []

# Load stop names once when the server starts.
stop_names = {}
with open(data_folder / "stops.txt", encoding="utf-8-sig", newline="") as file:
    for stop in csv.DictReader(file):
        stop_names[stop["stop_id"]] = stop["stop_name"]
        transport_stops.append(
            {
                "id": stop["stop_id"],
                "name": stop["stop_name"],
                "latitude": float(stop["stop_lat"]),
                "longitude": float(stop["stop_lon"]),
            }
        )


# nearby stop is calculated using the havesine formula
def find_nearby_stops(origin):
    nearby_stops = []

    origin_latitude = math.radians(origin["latitude"])
    origin_longitude = math.radians(origin["longitude"])

    for stop in transport_stops:
        stop_latitude = math.radians(stop["latitude"])
        stop_longitude = math.radians(stop["longitude"])

        latitude_difference = stop_latitude - origin_latitude
        longitude_difference = stop_longitude - origin_longitude

        a = (
            math.sin(latitude_difference / 2) ** 2
            + math.cos(origin_latitude)
            * math.cos(stop_latitude)
            * math.sin(longitude_difference / 2) ** 2
        )
        a = min(1, max(0, a))
        distance_km = 6371 * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))

        if distance_km <= 1:
            nearby_stop = stop.copy()
            nearby_stop["distanceKm"] = distance_km
            nearby_stops.append(nearby_stop)

    # Return up to three stops, closest first.
    nearby_stops.sort(key=lambda stop: stop["distanceKm"])
    return nearby_stops[:3]


# Load route numbers and names, using each route ID as the dictionary key.
transport_routes = {}
with open(data_folder / "routes.txt", encoding="utf-8-sig", newline="") as file:
    for route in csv.DictReader(file):
        transport_routes[route["route_id"]] = {
            "routeNumber": route["route_short_name"],
            "routeName": route["route_long_name"],
        }


# Load the environment file beside main.py.
env_file = Path(__file__).resolve().parent / "chesney.env"
load_dotenv(env_file)

# reads the key
geoapify_api_key = os.getenv("GEOAPIFY_API_KEY")

if not geoapify_api_key:
    raise RuntimeError("Add GEOAPIFY_API_KEY to chesney.env.")


# Calculate car emissions per person using the selected vehicle type.
def calculatecar(route, vehicle):
    factor = data["vehicles"][vehicle["type"]]["value"]
    return (route["distanceKm"] * factor) / vehicle["occupancy"]


# Add emissions from bus legs. Walking legs add zero.
def calculatebus(route):
    factor = data["vehicles"]["bus"]["value"]
    total = 0

    for leg in route["legs"]:
        if leg["mode"] == "bus":
            emissions = leg["distanceKm"] * factor
            total += emissions

    return total


#  #test cases for both car and bus mi amor
# test_car_route = {"distanceKm": 11}
# test_vehicle = {"type": "petrol", "occupancy": 2}

# car_result = calculatecar(test_car_route, test_vehicle)
# print("Car emissions:", car_result)

# test_bus_route = {
#     "legs": [
#         {"mode": "walk", "distanceKm": 0.5},
#         {"mode": "bus", "distanceKm": 9},
#         {"mode": "walk", "distanceKm": 0.5}
#     ]
# }

# bus_result = calculatebus(test_bus_route)
# print("Bus emissions:", bus_result)

# function for fetching a car route

# this loads the car route using the api


def get_car_route(origin, destination):
    # Geoapify expects latitude,longitude for each location.
    start = f'{origin["latitude"]},{origin["longitude"]}'
    end = f'{destination["latitude"]},{destination["longitude"]}'

    parameters = {
        "waypoints": f"{start}|{end}",
        "mode": "drive",
        "format": "geojson",
        "units": "metric",
        "apiKey": geoapify_api_key,
    }

    # if the request takes to long it stops waiting
    with httpx.Client(timeout=15) as client:
        response = client.get("https://api.geoapify.com/v1/routing", params=parameters)

        response.raise_for_status()

        return response.json()

    # method to call the public transport route


def get_public_transport_updates():

    api_key = os.getenv("NTA_PRIMARY_KEY")
    if not api_key:
        raise RuntimeError("Add NTA_PRIMARY_KEY to chesney.env.")

    url = "https://api.nationaltransport.ie/gtfsr/v2/TripUpdates"
    headers = {"x-api-key": api_key}
    parameters = {"format": "json"}

    with httpx.Client(timeout=15) as client:
        response = client.get(url, headers=headers, params=parameters)

        # Stop here if the API rejects the request.
        response.raise_for_status()

        # Convert the JSON response into a Python dictionary.
        return response.json()


def get_walk_route(origin, destination):
    start = f'{origin["latitude"]},{origin["longitude"]}'
    end = f'{destination["latitude"]},{destination["longitude"]}'

    parameters = {
        "waypoints": f"{start}|{end}",
        "mode": "walk",
        "format": "geojson",
        "units": "metric",
        "apiKey": geoapify_api_key,
    }
    with httpx.Client(timeout=15) as client:
        response = client.get("https://api.geoapify.com/v1/routing", params=parameters)

        response.raise_for_status()

        return response.json()


def get_bicycle_route(origin, destination):
    start = f'{origin["latitude"]},{origin["longitude"]}'
    end = f'{destination["latitude"]},{destination["longitude"]}'

    parameters = {
        "waypoints": f"{start}|{end}",
        "mode": "bicycle",
        "format": "geojson",
        "units": "metric",
        "apiKey": geoapify_api_key,
    }
    with httpx.Client(timeout=15) as client:
        response = client.get("https://api.geoapify.com/v1/routing", params=parameters)

        response.raise_for_status()

        return response.json()


def calorie_calculator(weight, duration):
    return (3.8 * 3.5 * weight * duration) / 200


def cycle_calculator(weight, duration):
    return (4.3 * 3.5 * weight * duration) / 200


@app.get("/api/health/status")
def health():
    return {"success": True, "status": "ok"}


@app.post("/api/journeys/plan")
def journey(body: dict):
    errors = []
    origin=body.get("origin")

    stop_id = body.get("stopId")
    weight = body.get("weight")

    # Check the origin and destination coordinates.
    for field in ["origin", "destination"]:
        location = body.get(field)

        if not isinstance(location, dict):
            errors.append(f"{field} must contain latitude and longitude.")
            continue

        latitude = location.get("latitude")

        if type(latitude) not in (int, float) or not (-90 <= latitude <= 90):
            errors.append(f"{field}.latitude must be a number between -90 and 90.")

        longitude = location.get("longitude")

        if type(longitude) not in (int, float) or not (-180 <= longitude <= 180):
            errors.append(f"{field}.longitude must be a number between -180 and 180.")

    supported_modes = ["car", "bus", "bicycle", "walk"]
    allowed_modes = body.get("allowedModes")

    # Check that allowed modes is a list with at least one item.
    if not isinstance(allowed_modes, list) or len(allowed_modes) == 0:
        errors.append("allowedModes must be a list containing at least one mode.")
    else:
        for mode in allowed_modes:
            if mode not in supported_modes:
                errors.append("allowedModes only supports car, bus, bicycle and walk.")
                break

    # Check that the time limit is a positive, finite number.
    max_duration = body.get("maxDurationMinutes")

    if type(max_duration) not in (int, float):
        errors.append("maxDurationMinutes must be a number greater than zero.")
    elif max_duration <= 0 or max_duration == math.inf or max_duration != max_duration:
        errors.append("maxDurationMinutes must be a number greater than zero.")

    # Check whether the user requested car travel.
    car_requested = False
    walk_requested = False
    cycle_requeted = False
    bus_requested = False

    # TODO: add to the bus routes

    if isinstance(allowed_modes, list):
        car_requested = "car" in allowed_modes
        walk_requested = "walk" in allowed_modes
        cycle_requeted = "bicycle" in allowed_modes
        # bus_requested =  "bus" in allowed_modes

    # Check weight before using it in the walking or cycling calculator.
    if walk_requested or cycle_requeted:
        if type(weight) not in (int, float):
            errors.append("weight must be a number.")
        elif not math.isfinite(weight) or weight <= 0:
            errors.append("weight must be a number greater than zero.")

    # Check car details when supplied or when car travel is requested.
    if car_requested or "vehicle" in body:
        supported_vehicles = ["petrol", "diesel", "hybrid", "electric"]
        vehicle = body.get("vehicle")

        if not isinstance(vehicle, dict):
            errors.append("vehicle must contain a type and occupancy.")
        else:
            vehicle_type = vehicle.get("type")
            occupancy = vehicle.get("occupancy")

            if vehicle_type not in supported_vehicles:
                errors.append(
                    "vehicle.type must be petrol, diesel, hybrid or electric."
                )

            if type(occupancy) is not int or occupancy < 1:
                errors.append("vehicle.occupancy must be a whole number of at least 1.")

    # Send all validation errors back to the user.
    if len(errors) > 0:
        return JSONResponse(
            status_code=400, content={"success": False, "errors": errors}
        )

    # Stop if none of the currently connected modes were requested.
    if (
        not car_requested
        and not walk_requested
        and not cycle_requeted
        and not bus_requested
        and stop_id is None
    ):
        return JSONResponse(
            status_code=400,
            content={
                "message": "Choose car, cycle, bus, walk. Other modes are not connected yet."
            },
        )

    # Find up to three stops within 1 km of the validated starting location.
    nearby_stops = find_nearby_stops(body["origin"])

    response = {
        "dataSource": "geoapify",
        "factorSource": data["source"],
        "factorVersion": data["version"],
        "routes": [],  
        "nearbyStops": nearby_stops
    }

    # An empty list means no stops were found within the search distance.
    if len(nearby_stops) == 0:
        response["nearbyStopsMessage"] = "No public transport stops were found within 1 km of your starting location."

    # Give each nearby stop its own list of live departures.
    departures_by_stop = {}
    for nearby_stop in nearby_stops:
        nearby_stop["departures"] = []
        departures_by_stop[nearby_stop["id"]] = nearby_stop["departures"]

    # Also keep supporting a stop ID supplied manually in the request.
    if stop_id is not None and stop_id not in departures_by_stop:
        departures_by_stop[stop_id] = []

    # Fetch the feed once, then use it for all the selected stops.
    if departures_by_stop:
        try:
            updates = get_public_transport_updates()
        except httpx.TimeoutException:
            return JSONResponse(
                status_code=504,
                content={
                    "message": "The public transport service took too long. Try again."
                },
            )
        except httpx.HTTPStatusError:
            return JSONResponse(
                status_code=502,
                content={
                    "message": "The public transport service rejected the request. Check the NTA key and quota."
                },
            )
        except httpx.RequestError:
            return JSONResponse(
                status_code=502,
                content={
                    "message": "Could not connect to the public transport service."
                },
            )
        except (ValueError, RuntimeError):
            return JSONResponse(
                status_code=502,
                content={
                    "message": "Check the NTA key configuration and public transport response."
                },
            )

        # Each entity contains an update for one trip.
        for entity in updates.get("entity", []):
            trip_update = entity.get("trip_update", {})
            trip = trip_update.get("trip", {})

            # Find readable route details from the timetable data.
            route_id = trip.get("route_id")
            route_details = transport_routes.get(route_id, {})

            # Keep updates for nearby stops and any manually selected stop.
            for stop in trip_update.get("stop_time_update", []):
                matching_stop_id = stop.get("stop_id")
                if matching_stop_id in departures_by_stop:
                    departure = stop.get("departure", {})
                    arrival = stop.get("arrival", {})
                    time = departure.get("time")

                    # Use arrival time when departure time is unavailable.
                    if time is None:
                        time = arrival.get("time")

                    # Skip updates with no arrival or departure time.
                    if time is None:
                        continue

                    # Some updates provide a time without a delay value.
                    delay_seconds = departure.get("delay")
                    if delay_seconds is None:
                        delay_seconds = arrival.get("delay")

                    delay_minutes = None
                    if delay_seconds is not None:
                        delay_minutes = round(delay_seconds / 60)

                    departures_by_stop[matching_stop_id].append(
                        {
                            "stopId": matching_stop_id,
                            "stopName": stop_names.get(matching_stop_id),
                            "tripId": trip.get("trip_id"),
                            "routeId": route_id,
                            "routeNumber": route_details.get("routeNumber"),
                            "routeName": route_details.get("routeName"),
                            "time": int(time),
                            "delayMinutes": delay_minutes,
                            
                        }
                    )

        # Sort each stop's departures and add readable Irish times.
        for departures in departures_by_stop.values():
            departures.sort(key=lambda departure: departure["time"])
            for departure in departures:
                departure["departureTime"] = datetime.fromtimestamp(
                    departure["time"], tz=ZoneInfo("Europe/Dublin")
                ).strftime("%H:%M")

        # Preserve the separate results for a manually supplied stop ID.
        if stop_id is not None:
            response["publicTransportDepartures"] = departures_by_stop[stop_id]

    if walk_requested:
        try:
            route_data_walk = get_walk_route(body["origin"], body["destination"])
        except httpx.TimeoutException:
            return JSONResponse(
                status_code=504,
                content={"message": "The routing service took too long. Try again."},
            )
        except httpx.HTTPStatusError:
            # Keep the provider's request URL private because it contains the key.
            return JSONResponse(
                status_code=502,
                content={
                    "message": "The routing service rejected the request. Check the API key and quota."
                },
            )
        except httpx.RequestError:
            return JSONResponse(
                status_code=502,
                content={"message": "Could not connect to the routing service."},
            )
        except ValueError:
            return JSONResponse(
                status_code=502,
                content={"message": "The routing service returned invalid JSON."},
            )

        # error handling of the returned data
        if not isinstance(route_data_walk, dict) or not isinstance(
            route_data_walk.get("features"), list
        ):
            return JSONResponse(
                status_code=502,
                content={
                    "message": "The routing service returned an unexpected response."
                },
            )

        if len(route_data_walk["features"]) == 0:
            return JSONResponse(
                status_code=404, content={"message": "No walking route was found ."}
            )

        try:
            first_route = route_data_walk["features"][0]
            properties = first_route["properties"]
            distance_metres = properties["distance"]
            duration_seconds = properties["time"]
            geometry = first_route["geometry"]
        except (KeyError, TypeError):
            return JSONResponse(
                status_code=502,
                content={"message": "The routing response is missing route details."},
            )

        # The number must be zero or greater in order for it to work.
        for value in [distance_metres, duration_seconds]:
            if type(value) not in (int, float) or not (0 <= value < math.inf):
                return JSONResponse(
                    status_code=502,
                    content={
                        "message": "The routing response contains an invalid distance or time."
                    },
                )

        # this code snippet adds the calorie calcualtion for the user when he choses the wal or mah

        distance_km = round(distance_metres / 1000)
        duration_minutes = round((duration_seconds / 60))

        potential_calories = round(calorie_calculator(weight, duration_minutes))

        route_dictionary = {
            "id": "geoapify-walk",
            "name": "Walking Route",
            "mode": "walk",
            "calories": potential_calories,
            "distanceKm": distance_km,
            "durationMinutes": duration_minutes,
            # "geometry": geometry,
            "legs": [
                {
                    "mode": "walk",
                    "distanceKm": distance_km,
                    "durationMinutes": duration_minutes,
                }
            ],
        }
        route_dictionary["estimatedEmissionsKgCO2e"] = 0
        response["routes"].append(route_dictionary)

    if cycle_requeted:
        try:
            route_data_cycle = get_bicycle_route(body["origin"], body["destination"])
        except httpx.TimeoutException:
            return JSONResponse(
                status_code=504,
                content={"message": "The routing service took too long. Try again."},
            )
        except httpx.HTTPStatusError:
            # Keep the provider's request URL private because it contains the key.
            return JSONResponse(
                status_code=502,
                content={
                    "message": "The routing service rejected the request. Check the API key and quota."
                },
            )
        except httpx.RequestError:
            return JSONResponse(
                status_code=502,
                content={"message": "Could not connect to the routing service."},
            )
        except ValueError:
            return JSONResponse(
                status_code=502,
                content={"message": "The routing service returned invalid JSON."},
            )

        # error handling of the returned data
        if not isinstance(route_data_cycle, dict) or not isinstance(
            route_data_cycle.get("features"), list
        ):
            return JSONResponse(
                status_code=502,
                content={
                    "message": "The routing service returned an unexpected response."
                },
            )

        if len(route_data_cycle["features"]) == 0:
            return JSONResponse(
                status_code=404, content={"message": "No cyclcing route was found ."}
            )

        try:
            first_route = route_data_cycle["features"][0]
            properties = first_route["properties"]
            distance_metres = properties["distance"]
            duration_seconds = properties["time"]
            geometry = first_route["geometry"]
        except (KeyError, TypeError):
            return JSONResponse(
                status_code=502,
                content={"message": "The routing response is missing route details."},
            )

        # The number must be zero or greater in order for it to work.
        for value in [distance_metres, duration_seconds]:
            if type(value) not in (int, float) or not (0 <= value < math.inf):
                return JSONResponse(
                    status_code=502,
                    content={
                        "message": "The routing response contains an invalid distance or time."
                    },
                )
        distance_km = round((distance_metres / 1000))
        duration_minutes = round((duration_seconds / 60))

        potential_calories = round(cycle_calculator(weight, duration_minutes))
        route_dictionary = {
            "id": "geoapify-bicycle",
            "name": "bicycle",
            "mode": "bicycle",
            "calories": potential_calories,
            "distanceKm": distance_km,
            "durationMinutes": duration_minutes,
            # "geometry": geometry,
            "legs": [
                {
                    "mode": "bicycle",
                    "distanceKm": distance_km,
                    "durationMinutes": duration_minutes,
                }
            ],
        }
        route_dictionary["estimatedEmissionsKgCO2e"] = 0
        response["routes"].append(route_dictionary)

    if car_requested:
        try:
            route_data = get_car_route(body["origin"], body["destination"])
        except httpx.TimeoutException:
            return JSONResponse(
                status_code=504,
                content={"message": "The routing service took too long. Try again."},
            )
        except httpx.HTTPStatusError:
            # Keep the provider's request URL private because it contains the key.
            return JSONResponse(
                status_code=502,
                content={
                    "message": "The routing service rejected the request. Check the API key and quota."
                },
            )
        except httpx.RequestError:
            return JSONResponse(
                status_code=502,
                content={"message": "Could not connect to the routing service."},
            )
        except ValueError:
            return JSONResponse(
                status_code=502,
                content={"message": "The routing service returned invalid JSON."},
            )

        # Check the returned data before trying to read its first route.
        if not isinstance(route_data, dict) or not isinstance(
            route_data.get("features"), list
        ):
            return JSONResponse(
                status_code=502,
                content={
                    "message": "The routing service returned an unexpected response."
                },
            )

        if len(route_data["features"]) == 0:
            return JSONResponse(
                status_code=404, content={"message": "No driving route was found."}
            )

        try:
            first_route = route_data["features"][0]
            properties = first_route["properties"]
            distance_metres = properties["distance"]
            duration_seconds = properties["time"]
            geometry = first_route["geometry"]
        except (KeyError, TypeError):
            return JSONResponse(
                status_code=502,
                content={"message": "The routing response is missing route details."},
            )

        # the number must be zero or greater in order for it to work
        for value in [distance_metres, duration_seconds]:
            if type(value) not in (int, float) or not (0 <= value < math.inf):
                return JSONResponse(
                    status_code=502,
                    content={
                        "message": "The routing response contains an invalid distance or time."
                    },
                )

        distance_km = round(distance_metres / 1000)
        duration_minutes = round((duration_seconds / 60))

        # TODO: look for an api that searches for car models type and the feul they use too
        route_dictionary = {
            "id": "geoapify-car",
            "name": "Driving Route",
            "mode": "car",
            "distanceKm": distance_km,
            "durationMinutes": duration_minutes,
            # "geometry": geometry,
            "legs": [
                {
                    "mode": "car",
                    "distanceKm": distance_km,
                    "durationMinutes": duration_minutes,
                }
            ],
        }

        # Calculate estimated emissions using the user's vehicle and occupancy.
        vehicle = body["vehicle"]
        route_dictionary["estimatedEmissionsKgCO2e"] = calculatecar(
            route_dictionary, vehicle
        )
        route_dictionary["vehicleType"] = vehicle["type"]
        route_dictionary["emissionFactor"] = data["vehicles"][vehicle["type"]]

        # Add the car route to the same list as the walking route.
        response["routes"].append(route_dictionary)

    # Find the fastest route.
    fastest_route = None
    for route in response["routes"]:
        if fastest_route == None:
            fastest_route = route
        elif route["durationMinutes"] < fastest_route["durationMinutes"]:
            fastest_route = route

    # Find the route with the lowest emissions.
    lowest_emission_route = None
    for route in response["routes"]:
        if lowest_emission_route is None:
            lowest_emission_route = route
        elif (
            route["estimatedEmissionsKgCO2e"]
            < lowest_emission_route["estimatedEmissionsKgCO2e"]
        ):
            lowest_emission_route = route
        elif (
            route["estimatedEmissionsKgCO2e"]
            == lowest_emission_route["estimatedEmissionsKgCO2e"]
            and route["durationMinutes"] < lowest_emission_route["durationMinutes"]
        ):
            lowest_emission_route = route

    # Choose the lowest-emission route within the user's time limit.
    recommended_route = None

    for route in response["routes"]:
        if route["durationMinutes"] <= body["maxDurationMinutes"]:
            if recommended_route is None:
                recommended_route = route
            elif (
                route["estimatedEmissionsKgCO2e"]
                < recommended_route["estimatedEmissionsKgCO2e"]
            ):
                recommended_route = route
            elif (
                route["estimatedEmissionsKgCO2e"]
                == recommended_route["estimatedEmissionsKgCO2e"]
                and route["durationMinutes"] < recommended_route["durationMinutes"]
            ):
                # When emissions match, choose the faster route.
                recommended_route = route

    # TODO: ai has to do this and explain why
    response["meetsTimeLimit"] = False

    # emmsions saved my car code
    # for route in response["routes"]:
    #     car_bike_comparison=route[2]["estimatedEmissionsKgCO2e"]-route[1]["estimatedEmissionsKgCO2e"]
    #     car_walk_comparison=route[2]["estimatedEmissionsKgCO2e"]-route[0]["estimatedEmissionsKgCO2e"]

    # response["emissionsSavedKgCO2ebywalking"]=car_bike_comparison
    # response["emissionsSavedKgCO2ebycycling"]=car_walk_comparison

    # this finds the car route
    car_route = None
    for route in response["routes"]:
        if route["mode"] == "car":
            car_route = route
            break

    response["estimatedemissionsSavedKgCO2ebycycling"] = None
    response["estimatedemissionsSavedKgCO2ebywalking"] = None
    response["additionalcycle-car"] = None
    response["additionaltraveltimewalk-car"] = None

    # this is the comparison code
    for route in response["routes"]:
        route["emissionsSavedKgCO2e"] = None
        route["additionalMinutes"] = None

        if car_route is not None:
            route["emissionsSavedKgCO2e"] = (
                car_route["estimatedEmissionsKgCO2e"]
                - route["estimatedEmissionsKgCO2e"]
            )
            route["additionalMinutes"] = (
                route["durationMinutes"] - car_route["durationMinutes"]
            )

            if route["mode"] == "bicycle":
                response["estimatedemissionsSavedKgCO2ebycycling"] = route[
                    "emissionsSavedKgCO2e"
                ]
                response["additionalcycle-car"] = route["additionalMinutes"]

            if route["mode"] == "walk":
                response["estimatedemissionsSavedKgCO2ebywalking"] = round(
                    route["emissionsSavedKgCO2e"]
                )
                response["additionaltraveltimewalk-car"] = round(
                    route["additionalMinutes"]
                )

    # if there is no recommended route= pick the fastest route

    if fastest_route is None:
        response["recommendationReason"] = "cant find any thing for this specific route"
    elif recommended_route is None:
        recommended_route = fastest_route
        response["recommendationReason"] = (
            "The time limit is too short. Showing the fastest route."
        )
    else:
        response["meetsTimeLimit"] = True
        response["recommendationReason"] = (
            "Lowest estimated emissions within your time limit, choosing the faster route when emissions match."
        )

    # when no routes are avalaible all these values will appear as none
    response["fastestRouteId"] = None
    response["lowestEmissionRouteId"] = None
    response["recommendedRouteId"] = None

    if fastest_route is not None:
        response["fastestRouteId"] = fastest_route["id"]

    if lowest_emission_route is not None:
        response["lowestEmissionRouteId"] = lowest_emission_route["id"]
    if recommended_route is not None:
        response["recommendedRouteId"] = recommended_route["id"]

    return response
