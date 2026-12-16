import math

import ee

pi = math.pi
SIG = 4.901e-9


def et(
    lai,
    lst,
    albedo,
    emissivity,
    elevation,
    lc_aero_mask,
    lc_water_mask,
    tmin,
    tmax,
    qa,
    u10,
    srad,
    meteo_elevation,
    time_start,
    latitude=None,
    longitude=None,
):
    """RADET Daily Evapotranspiration [mm day-1].

    Parameters
    ----------
    lai : ee.Image
        Leaf area index.
    lst : ee.Image
        Land surface temperature [K].
    albedo : ee.Image
        Surface albedo.
    emissivity : ee.Image
        Broad-band surface emissivity.
    elevation : ee.Image
        Elevation [m].
    lc_aero_mask : ee.Image
        Mask of landcover classes where aerodynamic enhancement should be applied.
    lc_water_mask : ee.Image
        Mask of water landcover classes for setting soil surface relative humidity.
    tmin : ee.Image
        Minimum daily air temperature [K].
    tmax : ee.Image
        Maximum daily air temperature [K].
    qa : ee.Image
        Daily specific humidity.
    u10 : ee.Image
        Daily average wind speed at 10 m height [m s-1].
    srad : ee.Image
        Incoming solar radiation [W m-2].
    meteo_elevation : ee.Image
        Meteorology elevation used for lapsing the air temperature [m].
    time_start : str, int, ee.Number, ee.Date
        Time start of the image.
        Can be any value or object that can be passed to ee.Date().
    latitude : ee.Image, optional
        Latitude [deg].
    longitude : ee.Image, optional
        Latitude [deg].

    Returns
    -------
    ee.Image

    Reference
    ----------
    [Kim2026] Kim, Y., Huntington, J., Comini de Andrade, B., Johnson, M.,
        Volk, J., Majumdar, S., Morton, C., & ReVelle, P. (2026).
        Thermodynamically constrained surface energy balance using medium
        resolution remote sensing for efficient evapotranspiration mapping.
        *Remote Sensing of Environment*, 344, 115510.
        https://doi.org/10.1016/j.rse.2026.115510

    """

    if latitude is None:
        latitude = ee.Image.pixelLonLat().select(["latitude"])
    if longitude is None:
        longitude = ee.Image.pixelLonLat().select(["longitude"])

    ##########################
    # Meteorological variables
    ##########################

    # Air pressure (kPa)
    p_air = ee.Image().expression("101.3 * ((293 - 0.0065 * elev) / 293) ** 5.26", {"elev": elevation})

    # Psychrometric constant
    gamma = ee.Image().expression("p_air * 0.000665", {"p_air": p_air})

    # Wind speed at 2 m height (m s-1)
    u2 = ee.Image().expression("u10 * 4.87 / log(67.8 * 10 - 5.42)", {"u10": u10})

    # Vapor pressure (kPa)
    ea = ee.Image().expression("qa * p_air / ((1 - 0.622) * qa + 0.622)", {"p_air": p_air, "qa": qa})

    ###################################################
    # Temperature variables after lapse rate correction
    ###################################################

    tmaxK_cor = add_lapse_correction(tmax, elevation, meteo_elevation)
    tminK_cor = add_lapse_correction(tmin, elevation, meteo_elevation)

    # Average air temperature (K)
    t_avg = tminK_cor.add(tmaxK_cor).multiply(0.5)

    # Saturation vapor pressure (kPa)
    esat = ee.Image().expression("0.6108 * exp(17.27 * (t - 273.15) / ((t - 273.15) + 237.3))", {"t": t_avg})

    # Slope of the saturation vapor pressure curve
    delta = ee.Image().expression(
        "2503 * exp(17.27 * (t - 273.15) / ((t - 273.15) + 237.3)) / ((t - 273.15) + 237.3) ** 2",
        {"t": t_avg}
    )

    ############################################
    # Clear Sky terms and slope shade correction
    ############################################

    # Clear-Sky terms
    Rs_MJ, Ra_MJ, fcd, sunrise_ts = clear_sky_terms(time_start, latitude, elevation, srad)

    # Surface shortwave correction based on shade effect (Allen et al., 2006)
    Rs_MJ_cor = terrain_shade_correct_srad(Rs_MJ, Ra_MJ, elevation, time_start, albedo, latitude, longitude)
    
    #########################################
    # Other variables independent to mu terms
    #########################################

    # Transmissivity
    tauL, tauS, fc = transmissivities(lai)
    
    # Downward long wave from atmosphere
    Rld_MJ = Rld_atm_ASCE(emissivity, fcd, ea, t_avg)

    # Downward long wave from atmosphere at night
    Rld_night_MJ = Rld_atm_ASCE(emissivity, fcd, ea, tminK_cor)

    # minimum LST
    LST_min = tminK_cor.subtract(1)

    # Daily mean LST 
    LST_avg = daily_avg_lst(LST_min, lst, sunrise_ts, t_avg)

    ###################################
    # Initial guess: mu_s = 1, mu_c = 1
    ###################################

    mu_c = ee.Number(1)
    mu_s = ee.Number(1)

    # Soil surface relative humidity (mu_s=1 leads to RHs = RHa)
    RHs = ea.divide(esat)

    # Soil and canopy LST
    LST_canopy = canopy_LST(LST_avg, t_avg, fc, mu_c, mu_s, RHs, delta, gamma)
    LST_soil = soil_LST(LST_avg, LST_canopy, Rs_MJ_cor, Rld_MJ, tauS, tauL, emissivity, albedo)

    # Daily net radiation (total, canopy, and soil) (MJ m-2 d-1)
    Rn, Rnc, Rns = net_radiation(emissivity, LST_canopy, LST_soil, Rs_MJ_cor, Rld_MJ, albedo, tauS, tauL)

    # Daily soil heat flux and available energy (MJ m-2 d-1)
    G, AEs = soil_heat_flux(Rns, Rld_night_MJ, tauL, sunrise_ts, LST_min, emissivity)

    # Isothermal canopy net radiation and isothermal soil available energy
    Rnci = isothermal_canopy_net_radiation(Rnc, tauL, emissivity, t_avg, LST_canopy)
    AEsi = isothermal_soil_available_energy(AEs, emissivity, t_avg, LST_soil)

    # mu terms
    mu_c = mu_canopy(Rnc, Rnci, delta, gamma)
    mu_s = mu_soil(AEs, AEsi, RHs, delta, gamma)

    ###########################
    ### Second run
    ###########################

    # Soil surface relative humidity
    RHs = RHs_model(ea, esat, delta, LST_soil, t_avg, mu_s, lc_water_mask)
    
    # Soil and canopy LST
    LST_canopy = canopy_LST(LST_avg, t_avg, fc, mu_c, mu_s, RHs, delta, gamma)
    LST_soil = soil_LST(LST_avg, LST_canopy, Rs_MJ_cor, Rld_MJ, tauS, tauL, emissivity, albedo)

    # Daily net radiation (total, canopy, and soil) (MJ m-2 d-1)
    Rn, Rnc, Rns = net_radiation(emissivity, LST_canopy, LST_soil, Rs_MJ_cor, Rld_MJ, albedo, tauS, tauL)

    # Daily soil heat flux and available energy (MJ m-2 d-1)
    G, AEs = soil_heat_flux(Rns, Rld_night_MJ, tauL, sunrise_ts, LST_min, emissivity)

    # Isothermal canopy net radiation and isothermal soil available energy
    Rnci = isothermal_canopy_net_radiation(Rnc, tauL, emissivity, t_avg, LST_canopy)
    AEsi = isothermal_soil_available_energy(AEs, emissivity, t_avg, LST_soil)

    # mu terms
    mu_c = mu_canopy(Rnc, Rnci, delta, gamma)
    mu_s = mu_soil(AEs, AEsi, RHs, delta, gamma)

    ###########################
    # ET model (mm/day)
    ###########################

    # ET_DIF (mm/day)
    ET_DIF = DIF_model(Rnc, AEs, RHs, mu_c, mu_s, delta, gamma)

    # Penman aerodynamic term
    ET_Aero = aerodynamic_term(lc_aero_mask, fc, LST_soil, RHs, delta, gamma, u2, esat, ea)

    return ET_DIF.add(ET_Aero).rename("ET")


def transmissivities(lai):
    """Daily longwave transmissivity, shortwave transmissivity, and canopy fraction

    Parameters
    ----------
    lai : ee.Image
        Leaf area index.

    Returns
    -------
    tauL : ee.Image
    tauS : ee.Image
    fc : ee.Image

    """
    tauL = lai.expression("exp(-0.95 * lai)", {"lai": lai}).clamp(0.01, 1).rename("tauL")
    tauS = lai.expression("exp(-0.56 * lai)", {"lai": lai}).clamp(0.01, 1).rename("tauS")
    fc = lai.expression("1 - exp(-0.4 * lai)", {"lai": lai}).clamp(0.01, 1).rename("fc")

    return tauL, tauS, fc


def water_mask(landcover, water_classes):
    """Landcover water mask

    Parameters
    ----------
    landcover : ee.Image
        Landcover image.
    water_classes : list
        Water landcover class values.

    Returns
    -------
    ee.Image

    """
    return landcover.remap(water_classes, [1] * len(water_classes), 0).eq(1).rename("water_mask")


def aerodynamic_mask(landcover, lai, aero_classes, aero_lai_classes):
    """Mask of landcovers where aerodynamic enhancement should be applied

    Parameters
    ----------
    landcover : ee.Image
        Landcover image with NLCD classes.
    lai : ee.Image
        Leaf area index.
    aero_classes : list
        Landcover class values where aerodynamic enhancement should be applied.
    aero_lai_classes : list
        Landcover class values where aerodynamic enhancement should be applied
        only for low LAI conditions.

    Returns
    -------
    ee.Image

    """
    aero = landcover.remap(aero_classes, [1] * len(aero_classes), 0).eq(1)
    if aero_lai_classes:
        aero = aero.Or(
            landcover.remap(aero_lai_classes, [1] * len(aero_lai_classes), 0).eq(1)
            .And(lai.lt(1))
        )

    return aero.rename("aero_mask")


def clear_sky_terms(time_start, lat, elev, srad):
    """

    Parameters
    ----------
    time_start : str, int, ee.Number, ee.Date
        Time start of the image.
        Can be any value or object that can be passed to ee.Date().
    lat : ee.Image
        Latitude [deg].
    elev : ee.Image
        Elevation [m].
    srad : ee.Image
        Incoming solar radiation [W m-2 d-1].

    Returns
    -------
    Rs_MJ : ee.Image
    Ra_MJ : ee.Image
    fcd : ee.Image
    sunrise_ts : ee.Image

    """
    J = ee.Number(ee.Date(time_start).getRelative("day", "year")).add(1)
    phi = lat.multiply(pi / 180)

    dr = ee.Image().expression("1 + 0.033 * cos(2 * PI / 365 * J)", {"PI": pi, "J": J})
    declination = ee.Image().expression("0.409 * sin(2 * PI / 365 * J - 1.39)", {"PI": pi, "J": J})
    cosW = ee.Image().expression("-tan(phi) * tan(delta)", {"phi": phi, "delta": declination})
    omega = cosW.clamp(-1, 1).acos()
    sunrise_ts = omega.multiply(24 / pi).divide(2).multiply(-1).add(12)

    Ra_MJ = phi.expression(
        "(24 / PI) * 4.92 * dr * (omega * sin(phi) * sin(delta) + cos(phi) * cos(delta) * sin(omega))",
        {"PI": pi, "dr": dr, "omega": omega, "phi": phi, "delta": declination},
    )
    Rso_MJ = elev.multiply(2e-5).add(0.75).multiply(Ra_MJ)

    Rs_MJ = srad.multiply(86400).divide(1e6)
    ratio = Rs_MJ.divide(Rso_MJ.where(Rso_MJ.eq(0), 1)).clamp(0.3, 1)
    fcd = ratio.multiply(1.35).subtract(0.35)

    return Rs_MJ.rename("Rs_MJ"), Ra_MJ.rename("Ra_MJ"), fcd.rename("fcd"), sunrise_ts.rename("sunrise_ts")


def daily_avg_lst(LST_min, lst, sunrise_ts, t_avg):
    """Daily mean land surface temperature

    Parameters
    ----------
    LST_min : ee.Image
        Daily minimum land surface temperature [K].
    lst : ee.Image
        Land Surface Temperature [K].
    sunrise_ts : ee.Image
        Local sunrise time.
    t_avg : ee.Image
        Average air temperature [K].

    Returns
    -------
    ee.Image

    """
    LST_max = lst.expression(
        "LST_min + (LST - LST_min) / (cos((10 - 12.5) / (12.5 - sunrise_ts) / 2 * PI))",
        {"PI": pi, "LST_min": LST_min, "LST": lst, "sunrise_ts": sunrise_ts},
    )

    return LST_max.add(LST_min).multiply(0.5).max(t_avg)


def canopy_LST(LST_avg, t_avg, fc, mu_c, mu_s, RHs, delta, gamma):
    """Canopy land surface temperature

    Parameters
    ----------
    LST_avg : ee.Image
        Daily mean land surface temperature [K].
    t_avg : ee.Image
        Average air temperature [K].
    fc : ee.Image
        Fraction of net radiation absorbed by the canopy.
    mu_c : ee.Image
        Nondimensional canopy parameter quantifying land-atmosphere coupling.
    mu_s : ee.Image
        Nondimensional soil parameter quantifying land-atmosphere coupling.    
    RHs : ee.Image
        Soil surface relative humidity.
    delta : ee.Image
        Slope of vapor pressure curve.
    gamma : ee.Image
        Psychrometric constant.

    Returns
    -------
    ee.Image

    """
    beta = ee.Image().expression(
        "fc / (fc + mu_s / mu_c * (1 - fc) * (delta + gamma * mu_c) / (delta * RHs + gamma * mu_s))",
        {"fc": fc, "delta": delta, "gamma": gamma, "RHs": RHs, "mu_c": mu_c, "mu_s": mu_s}
    )
    
    return ee.Image().expression(
        "t_avg + beta * (LST_avg - t_avg)", {"t_avg": t_avg, "LST_avg": LST_avg, "beta": beta}
    ).rename("LST_canopy")


def soil_LST(LST_avg, LST_canopy, Rs_MJ, Rld_MJ, tauS, tauL, emissivity, albedo):
    """Soil land surface temperature

    Parameters
    ----------
    LST_avg : ee.Image
        Daily mean land surface temperature [K].
    LST_canopy : ee.Image
        Canopy land surface temperature [K].
    t_avg : ee.Image
        Average air temperature [K].
    Rs_MJ : ee.Image
        Downward short wave radiation [MJ m-2 d-1].
    Rld_MJ : ee.Image
        Downward long wave radiation [MJ m-2 d-1].
    tauS : ee.Image
        Daily shortwave transmissivity.
    tauL : ee.Image
        Daily longwave transmissivity.
    emissivity : ee.Image
        Broad-band surface emissivity.
    albedo : ee.Image
        Surface albedo.

    Returns
    -------
    ee.Image

    """
    # Maximum soil LST
    LST_soil_max = ee.Image().expression(
        "((tauS * (1 - albedo) * Rs_MJ"
        " + tauL * Rld + (1-tauL) * emis * SIG * LST_canopy ** 4) / emis / SIG) ** (1 / 4)",
        {
            "tauS": tauS, "tauL": tauL, "Rs_MJ": Rs_MJ, "albedo": albedo,
            "Rld": Rld_MJ, "LST_canopy": LST_canopy, "emis": emissivity, "SIG": SIG
        }
    )
    LST_soil = ee.Image().expression(
        "((LST_avg ** 4 - (1 - tauL) * (LST_canopy) ** 4) / tauL) ** (1 / 4)",
        {"LST_canopy": LST_canopy, "LST_avg": LST_avg, "tauL": tauL}
    )

    return LST_soil.min(LST_soil_max).rename("LST_soil")


def RHs_model(ea, esat, delta, LST_soil, t_avg, mu_s, water):
    """Soil surface relative humidity

    Parameters
    ----------
    ea : ee.Image
        Vapor pressure [kPa].
    esat : ee.Image
        Saturated vapor pressure [kPa].
    delta : ee.Image
        Slope of vapor pressure curve
    LST_soil : ee.Image
        Soil land surface temperature [K].
    t_avg : ee.Image
        Average air temperature [K].
    mu_s : ee.Image
        Nondimensional soil parameter quantifying land-atmosphere coupling.
    water : ee.Image
        Water mask with water pixels assigned a value of 1.

    Returns
    -------
    ee.Image

    """
    RHs = ee.Image().expression(
        "ea / (esat + delta * (LST_soil - ta) * (mu_s - 1) / mu_s)",
        {"ea": ea, "esat": esat, "mu_s": mu_s, "delta": delta, "LST_soil": LST_soil, "ta": t_avg}
    )
    
    return RHs.where(water, 1).rename("RHs")


def net_radiation(emissivity, LST_canopy, LST_soil, Rs_MJ, Rld_MJ, albedo, tauS, tauL):
    """Daily total, canopy, and soil net radiation.

    Parameters
    ----------
    emissivity : ee.Image
        Broad-band surface emissivity.
    LST_canopy : ee.Image
        Canopy land surface temperature [K].
    LST_soil : ee.Image
        Soil land surface temperature [K].
    Rs_MJ : ee.Image
        Downward short wave radiation [MJ m-2 d-1].
    Rld_MJ : ee.Image
        Downward long wave radiation [MJ m-2 d-1].
    albedo : ee.Image
        Surface albedo.
    tauS : ee.Image
        Daily shortwave transmissivity.
    tauL : ee.Image
        Daily longwave transmissivity.

    Returns
    -------
    Rn : ee.Image
        Total net radiation [MJ m-2 d-1].
    Rnc : ee.Image
        Canopy net radiation [MJ m-2 d-1].
    Rns : ee.Image
        Soil net radiation [MJ m-2 d-1].

    """
    # Net radiation at soil
    Rns  = ee.Image().expression(
        "tauS * (1 - albedo) * Rs + tauL * Rld"
        " + (1 - tauL) * emis * SIG * LST_canopy ** 4 - emis * SIG * LST_soil ** 4",
        {
            "tauS": tauS, "tauL": tauL, "Rs": Rs_MJ, "albedo": albedo, "Rld": Rld_MJ,
            "emis": emissivity, "SIG": SIG, "LST_canopy": LST_canopy, "LST_soil": LST_soil
        }
    ).max(0).rename("Rns")

    # Net radiation at canopy
    Rnc  = ee.Image().expression(
        "(1 - tauS) * (1 - albedo) * Rs"
        " + (1 - tauL) * (Rld + emis * SIG * LST_soil ** 4 - 2 * emis * SIG * LST_canopy ** 4)",
        {
            "tauS": tauS, "tauL": tauL, "Rs": Rs_MJ, "albedo": albedo, "Rld": Rld_MJ,
            "emis": emissivity, "SIG": SIG, "LST_canopy": LST_canopy, "LST_soil": LST_soil
        }
    ).max(0).rename("Rnc")

    return Rnc.add(Rns).rename("Rn"), Rnc, Rns


def soil_heat_flux(Rns, Rld_night_MJ, tauL, sunrise_ts, LST_min, emissivity):
    """Daily soil heat flux and available energy from daytime and nighttime radiation.

    Parameters
    ----------
    Rns : ee.Image
        Daily soil net radiation [MJ m-2 d-1].
    Rld_night_MJ : ee.Image
        Downward longwave radiation estimated at night [MJ m-2 d-1].
        This is a full-day-equivalent rate, not energy integrated over the night.
    tauL : ee.Image
        Daily longwave transmissivity.
    sunrise_ts : ee.Image
        Local solar sunrise time [hours], between 0 and 12.
    LST_min : ee.Image
        Daily minimum land surface temperature [K].
    emissivity : ee.Image
        Broad-band surface emissivity.

    Returns
    -------
    G : ee.Image
        Daily soil heat flux [MJ m-2 d-1].
    AEs : ee.Image
        Daily soil available energy, Rns minus G [MJ m-2 d-1].

    References
    ----------
    .. [Norman1995] Norman, J., Kustas, W., & Humes, K. (1995).
       Source approach for estimating soil and vegetation energy fluxes in
       observations of directional radiometric surface temperature.
       *Agricultural and Forest Meteorology*, 77(3-4), 263-293.
       https://doi.org/10.1016/0168-1923(95)02265-Y

    .. [Voortman2015] Voortman, B., Bartholomeus, R., van der Zee, S.,
       Bierkens, M., & Witte, J. (2015). Quantifying energy and water fluxes
       in dry dune ecosystems of the Netherlands.
       *Hydrology and Earth System Sciences*, 19, 3787-3805.
       https://doi.org/10.5194/hess-19-3787-2015

    """
    daylength = ee.Image().expression("(12 - sunrise_ts) * 2", {"sunrise_ts": sunrise_ts})

    # Convert the full-day-equivalent longwave rate to W m-2 before subtraction.
    Rld_night_W = ee.Image(Rld_night_MJ).multiply(1e6).divide(86400)

    # Integrate the nighttime net longwave flux over the night [MJ m-2 d-1].
    # Preserve negative values to represent nighttime radiative cooling.
    Rns_night = ee.Image().expression(
        "tauL * (Rld_night_W - emissivity * 5.670367e-08 * LST_min ** 4)"
        " * 60 * 60 * (24 - daylength) / 1e6",
        {
            "tauL": tauL, "Rld_night_W": Rld_night_W, "emissivity": emissivity,
            "LST_min": LST_min, "daylength": daylength,
        },
    )
    Rns_day = Rns.subtract(Rns_night)

    # Retain the daytime soil heat flux fraction following Norman et al. (1995).
    Gratio_day = 0.35

    # Adopt 0.75 based on the bare-sand nighttime fraction of 0.761
    # reported by Voortman et al. (2015, Table 5).
    Gratio_night = 0.75

    G_daytime = Rns_day.multiply(Gratio_day)
    G_night = Rns_night.multiply(Gratio_night)
    G = G_daytime.add(G_night).rename("G")

    return G, Rns.subtract(G).rename("AEs")


def isothermal_canopy_net_radiation(Rnc, tauL, emissivity, t_avg, LST_canopy):
    """Isothermal canopy net radiation

    Parameters
    ----------
    Rnc : ee.Image
        Net radiation at the canopy [MJ m-2 d-1].
    tauL : ee.Image
        Daily longwave transmissivity.
    emissivity : ee.Image
        Broad-band surface emissivity.
    t_avg : ee.Image
        Average air temperature [K].
    LST_canopy : ee.Image
        Canopy land surface temperature [K].

    Returns
    -------
    ee.Image

    """
    return ee.Image().expression(
        "Rnc + 4 * 2 * (1 - tauL) * emis * SIG * ta ** 3 * (LST - ta)",
        {"Rnc": Rnc, "tauL": tauL, "emis": emissivity, "SIG": SIG, "ta": t_avg, "LST": LST_canopy}
    ).rename("Rnci")


def isothermal_soil_available_energy(AEs, emissivity, t_avg, LST_soil):
    """Isothermal soil available energy

    Parameters
    ----------
    AEs : ee.Image
        Available energy at the soil surface [MJ m-2 d-1].
    emissivity : ee.Image
        Broad-band surface emissivity.
    t_avg : ee.Image
        Average air temperature [K].
    LST_soil : ee.Image
        Soil land surface temperature [K].

    Returns
    -------
    ee.Image

    """
    # Soil conductive exchange coefficient
    gg = 1000 * ((pi / 86400) ** 0.5) * 86400 / (10 ** 6)

    return ee.Image().expression(
        "AEs + (4 * emis * SIG * ta ** 3 + gg) * (LST - ta)",
        {"AEs": AEs, "emis": emissivity, "SIG": SIG, "ta": t_avg, "LST": LST_soil, "gg": gg}
    ).rename("AEsi")


def mu_canopy(Rnc, Rnci, delta, gamma):
    """Nondimensional canopy parameter quantifying land-atmosphere coupling

    Parameters
    ----------
    Rnc : ee.Image
        Net radiation at the canopy [MJ m-2 d-1].
    Rnci : ee.Image
        Isothermal net radiation at the canopy [MJ m-2 d-1].
    delta : ee.Image
        Slope of vapor pressure curve.
    gamma : ee.Image
        Psychrometric constant.

    Returns
    -------
    ee.Image

    """

    Rnc_safe = Rnc.max(0.001)
    Rnci_safe = Rnci.max(Rnc_safe)
    
    return ee.Image().expression(
        "(Rnci + sqrt(Rnci ** 2 + 4 * delta / gamma * Rnc * (Rnci - Rnc))) / (2 * Rnc)",
        {"Rnc": Rnc_safe, "Rnci": Rnci_safe, "delta": delta, "gamma": gamma}
    ).max(1).rename("mu_c")


def mu_soil(AEs, AEsi, RHs, delta, gamma):
    """Nondimensional soil parameter quantifying land-atmosphere coupling

    Parameters
    ----------
    AEs : ee.Image
        Available energy at the soil surface [MJ m-2 d-1].
    AEsi : ee.Image
        Isothermal available energy at the soil surface [MJ m-2 d-1].
    RHs : ee.Image
        Soil surface relative humidity.
    delta : ee.Image
        Slope of vapor pressure curve.
    gamma : ee.Image
        Psychrometric constant.

    Returns
    -------
    ee.Image

    """

    AEs_safe = AEs.max(0.001)
    AEsi_safe = AEsi.max(AEs_safe)

    return ee.Image().expression(
        "(AEsi + sqrt(AEsi ** 2 + 4 * RHs * delta / gamma * AEs * (AEsi - AEs))) / (2 * AEs)",
        {"AEs": AEs_safe, "AEsi": AEsi_safe, "delta": delta, "gamma": gamma, "RHs": RHs}
    ).max(1).rename("mu_s")


def DIF_model(Rnc, AEs, RHs, mu_c, mu_s, delta, gamma):
    """Daily ET under diffusivity independent flux (DIF) assumption

    Parameters
    ----------
    Rnc : ee.Image
        Net radiation at the canopy [MJ m-2 d-1].
    AEs : ee.Image
        Available energy at the soil surface [MJ m-2 d-1].
    RHs : ee.Image
        Soil surface relative humidity.
    mu_c : ee.Image
        Nondimensional canopy parameter quantifying land-atmosphere coupling.
    mu_s : ee.Image
        Nondimensional soil parameter quantifying land-atmosphere coupling.
    delta : ee.Image
        Slope of vapor pressure curve.
    gamma : ee.Image
        Psychrometric constant.

    Returns
    -------
    ee.Image

    """
    return (
        Rnc.expression(
            "(Rnc * delta / (delta + gamma * mu_c) + RHs * delta / (RHs * delta + gamma * mu_s) * AEs) / 2.45",
            {"Rnc": Rnc, "delta": delta, "gamma": gamma, "AEs": AEs, "RHs": RHs, "mu_c": mu_c, "mu_s": mu_s},
        )
        .max(0).rename("ET_DIF")
    )


def aerodynamic_term(del_LC, fc, LST_soil, RHs, delta, gamma, u2, esat, ea):
    """Aerodynamic enhancement of daily ET for conditions/regions conducive to advection

    Parameters
    ----------
    del_LC : ee.Image
        Nondimensional parameter representing a land cover modulation of aerodynamic enhancement.
    fc : ee.Image
        Fraction of net radiation absorbed by the canopy.
    LST_soil : ee.Image
        Soil land surface temperature [K].
    RHs : ee.Image
        Soil surface relative humidity.
    delta : ee.Image
        Slope of vapor pressure curve.
    gamma : ee.Image
        Psychrometric constant.
    u2 : ee.Image
        Wind speed at 2 m height [m s-1].
    esat : ee.Image
        Saturation vapor pressure [kPa].
    ea : ee.Image
        Vapor pressure [kPa].

    Returns
    -------
    ee.Image

    """
    esat_LST_soil = ee.Image().expression(
        "0.6108 * exp(17.27 * (t - 273.15) / ((t - 273.15) + 237.3))", {"t": LST_soil}
    )

    del_water = ee.Image().expression(
        "fc + (1 - fc) * (RHs ** (esat_soil - esat_soil * RHs)) / (1 + exp(10 - LST_soil + 273.15))",
        {"fc": fc, "RHs": RHs, "esat_soil": esat_LST_soil, "LST_soil": LST_soil}
    )
    
    return ee.Image().expression(
        "del_LC * del_water * gamma / (delta + gamma) * (esat - ea) * 2.6 * (1 + 0.54 * u2)",
        {
            "gamma": gamma, "delta": delta, "u2": u2, "esat": esat, "ea":  ea,
            "del_water": del_water, "del_LC": del_LC
        }
    ).rename("ET_Aero")


def Rld_atm_ASCE(emissivity, fcd, ea, t_avg):
    """Downward long wave radiation from atmosphere

    Parameters
    ----------
    emissivity : ee.Image
        Broad-band surface emissivity.
    fcd : ee.Image
        Cloudiness fraction.
    ea : ee.Image
        Vapor pressure [kPa].
    t_avg : ee.Image
        Average air temperature [K].

    Returns
    -------
    ee.Image

    """
    return ee.Image().expression(
        "emissivity * SIG * (1 - fcd * (0.34 - 0.14 * ea ** 0.5)) * t_avg ** 4",
        {"emissivity": emissivity, "SIG": SIG, "fcd": fcd, "ea": ea, "t_avg": t_avg}
    ).rename("Rld")


def add_lapse_correction(ta, elev, elev_coarse):
    """Lapse adjust/correct coarse resolution air temperature

    Parameters
    ----------
    ta : ee.Image
        Air temperature [K].
    elev : ee.Image
        Elevation [m].
    elev_coarse : ee.Image
        Meteorology coarse resolution elevation [m].

    Returns
    -------
    ee.Image

    """
    lapse_corr = elev.subtract(elev_coarse).multiply(-0.0065)

    return ta.add(lapse_corr).rename("t_corrected")


#############################################################################
############ TERRAIN SHADE CORRECTION of SRAD (based on Allen et al., 2006)
#############################################################################
    
def terrain_shade_correct_srad(Rs_MJ, Ra_MJ, elev, time_start, albedo, latitude, longitude):
    """Terrain shade correction of daily solar radiation
    
    Parameters
    ----------
    Rs_MJ : ee.Image
        Incoming solar radiation [MJ m-2 d-1].
    Ra_MJ : ee.Image
        Extraterrestrial radiation [MJ m-2 d-1].
    elev : ee.Image
        Elevation [m].
    time_start : str, int, ee.Number, ee.Date
        Time start of the image.
        Can be any value or object that can be passed to ee.Date().
    albedo : float
        Surface albedo used in Eq.38 term
    latitude : ee.Image
        Latitude [deg].
    longitude : ee.Image
        Longitude [deg].

    Returns
    -------
    Rs_MJ_corr : ee.Image

    References
    ----------
    Allen et al., 2006-based

    """

    # 0) Julian date
    J = ee.Number(ee.Date(time_start).getRelative("day", "year")).add(1)

    # 1) tau = Rs / Ra (Eq.39)
    tau = Rs_MJ.divide(Ra_MJ.where(Ra_MJ.eq(0), 1)).clamp(0, 1)

    # 2) KB, KD (Eq.41)
    KB1 = ee.Image().expression("1.56 * tau - 0.55", {"tau": tau})
    KB2 = ee.Image().expression("0.022 - 0.28 * tau + 0.828 * tau ** 2 + 0.765 * tau ** 3", {"tau": tau})
    KB3 = ee.Image().expression("0.016 * tau", {"tau": tau})

    KB = KB1.where(tau.lt(0.42), KB2).where(tau.lt(0.175), KB3)
    KD = tau.subtract(KB)

    # 3) Integral of cosine theta (Eq.5 + Appendix A)
    def cosThetaIntegral(slope, aspect, doy, lat, lon):
        slope  = ee.Image(slope)
        aspect = ee.Image(aspect)
        lat    = ee.Image(lat).multiply(pi/180.0)  # rad
        doy    = ee.Image(doy)

        declination = ee.Image().expression("0.409 * sin(2 * pi / 365 * J - 1.39)", {"pi": pi, "J": doy})

        sin_d   = declination.sin()
        cos_d   = declination.cos()
        sin_phi = lat.sin()
        cos_phi = lat.cos()
        sin_s   = slope.sin()
        cos_s   = slope.cos()
        cos_g   = aspect.cos()
        sin_g   = aspect.sin()

        polarDay_NH   = declination.add(lat).gt(pi/2)
        polarDay_SH   = declination.add(lat).lt(-pi/2)
        condPolarDay  = polarDay_NH.Or(polarDay_SH)

        polarNight_NH  = declination.subtract(lat).gt(pi/2)
        polarNight_SH  = declination.subtract(lat).lt(-pi/2)
        condPolarNight = polarNight_NH.Or(polarNight_SH)

        v124_polarDay   = ee.Image(-pi)
        v224_polarDay   = ee.Image( pi)
        v124_polarNight = ee.Image(0)
        v224_polarNight = ee.Image(0)

        a = ee.Image().expression(
            "sd * cp * ss * cg - sd * sp * cs",
            {"sd": sin_d, "sp": sin_phi, "cp": cos_phi, "ss": sin_s, "cs": cos_s, "cg": cos_g}
        )
        b = ee.Image().expression(
            "cd * cp * cs + cd * sp * ss * cg",
            {"cd": cos_d, "sp": sin_phi, "cp": cos_phi, "ss": sin_s, "cs": cos_s, "cg": cos_g}
        )
        c = ee.Image().expression("cd * sg * ss", {"cd": cos_d, "sg": sin_g, "ss": sin_s})

        vS = ee.Image().expression("acos(-tan(phi) * tan(delta))", {"phi": lat, "delta": declination})
        vS_neg = vS.multiply(-1)

        def cosu(v):
            return ee.Image().expression("-a + b * cos(v) + c * sin(v)", {"a": a, "b": b, "c": c, "v": v})

        cosu_sunrise = cosu(vS_neg)
        cosu_sunset  = cosu(vS)

        disc = b.pow(2).add(c.pow(2)).subtract(a.pow(2)).max(0.0001)
        sqrt_disc = disc.sqrt()

        sin_v1_cand = ee.Image().expression(
            "(a * c - b * sqrtD) / (b * b + c * c)", {"a": a, "b": b, "c": c, "sqrtD": sqrt_disc}
        ).clamp(-1, 1)

        sin_v2_cand = ee.Image().expression(
            "(a * c + b * sqrtD) / (b * b + c * c)", {"a": a, "b": b, "c": c, "sqrtD": sqrt_disc}
        ).clamp(-1, 1)

        v1_raw = sin_v1_cand.asin()
        v2_raw = sin_v2_cand.asin()

        v1_mirror = v1_raw.multiply(-1).add(-pi)
        v2_mirror = v2_raw.multiply(-1).add( pi)

        cosu_v1  = cosu(v1_raw)
        cosu_v1m = cosu(v1_mirror)
        cosu_v2  = cosu(v2_raw)
        cosu_v2m = cosu(v2_mirror)

        # Step B: sunrise on slope
        v124 = vS_neg
        condB1 = cosu_sunrise.lte(cosu_v1).And(cosu_v1.lt(0.001))
        v124 = v124.where(condB1, v1_raw)

        condB3 = condB1.Not().And(cosu_v1m.lte(0.001)).And(v1_mirror.gt(vS_neg))
        v124 = v124.where(condB3, v1_mirror)
        v124 = v124.where(v124.lt(vS_neg), vS_neg)

        # Step C: sunset on slope
        v224 = vS
        condC1 = cosu_sunset.lte(cosu_v2).And(cosu_v2.lt(0.001))
        v224 = v224.where(condC1, v2_raw)

        condC3 = condC1.Not().And(cosu_v2m.lte(0.001)).And(v2_mirror.lt(vS))
        v224 = v224.where(condC3, v2_mirror)

        v224 = v224.where(v224.gt(vS), vS)

        noBeam = v224.lt(v124)

        # Step D: two beam period logic
        doStepD = sin_s.gt(sin_phi.multiply(cos_d).add(cos_phi.multiply(sin_d)))

        A = v2_raw
        B = v1_raw
        v224b = A.min(B)
        v124b = A.max(B)

        cosu_v224b = cosu(v224b)
        cosu_v124b = cosu(v124b)

        cond224_adj = cosu_v224b.lt(-0.001).Or(cosu_v224b.gt(0.001))
        v224b = v224b.where(cond224_adj, ee.Image().expression("-pi - v", {"pi": pi, "v": v224b}))

        cond124_adj = cosu_v124b.lt(-0.001).Or(cosu_v124b.gt(0.001))
        v124b = v124b.where(cond124_adj, ee.Image().expression("pi - v", {"pi": pi, "v": v124b}))

        constraintsOk = v224b.gte(v124).And(v124b.lte(v224))
        doStepD = doStepD.And(constraintsOk).And(noBeam.Not())

        def I(v1, v2):
            return ee.Image().expression(
                " sd * sp * cs * (v2 - v1)"
                "- sd * cp * ss * cg * (v2 - v1)"
                "+ cd * cp * cs * ( sin(v2) - sin(v1) )"
                "+ cd * sp * ss * cg * ( sin(v2) - sin(v1) )"
                "- cd * ss * sg * ( cos(v2) - cos(v1) )",
                {
                    "sd": sin_d, "cd": cos_d,
                    "sp": sin_phi, "cp": cos_phi,
                    "ss": sin_s, "cs": cos_s,
                    "cg": cos_g, "sg": sin_g,
                    "v1": v1, "v2": v2
                }
            )

        I_single = I(v124, v224).where(noBeam, 0)

        X = I(v224b, v124b)
        middayShade = X.lt(0)
        doStepD = doStepD.And(middayShade)

        I_total = I_single.where(doStepD, I(v124, v224b).add(I(v124b, v224)))

        return (
            ee.Image(0)
            .where(condPolarDay, I(v124_polarDay, v224_polarDay))
            .where(condPolarNight, 0)
            .where(condPolarDay.Not().And(condPolarNight.Not()), I_total)
            .max(0.0001)
        )

    # 4) daily_ratio (Eq.38)
    def daily_ratio(J, KB, KD, slope, aspect, lat, lon, albedo):
        doy = J

        cos_theta_flat  = cosThetaIntegral(ee.Image(0), ee.Image(0), doy, lat, lon)
        cos_theta_slope = cosThetaIntegral(slope, aspect, doy, lat, lon)
        cos_theta_slope = cos_theta_slope.where(cos_theta_flat.lte(0.0001), 0.0001)

        fB = cos_theta_slope.divide(cos_theta_flat)

        fi = ee.Image(0.75).add(slope.cos().multiply(0.25)).subtract(slope.multiply(0.5 / pi))

        sin_s_2 = slope.multiply(0.5).sin()

        fia = ee.Image().expression(
            "(1 - KB) * (1 + ((KB / (KB + KD)) ** 0.5) * (sin_s_2 ** 3)) * fi + fB * KB",
            {"KB": KB, "KD": KD, "fi": fi, "fB": fB, "sin_s_2": sin_s_2}
        )

        ratio = ee.Image().expression(
            "fB * KB / (KB + KD) + fia * KD / (KB + KD) + albedo * (1 - fi)",
            {"fB": fB, "fia": fia, "fi": fi, "KD": KD, "KB": KB, "albedo": albedo}
        )
        return ratio

    slope  = ee.Terrain.slope(elev).multiply(pi / 180.0)
    aspect = ee.Terrain.aspect(elev).subtract(180).multiply(pi / 180.0)

    shade_coeff2 = daily_ratio(J, KB, KD, slope, aspect, latitude, longitude, albedo)

    # Corrected SRAD
    return Rs_MJ.multiply(shade_coeff2).rename("Rs_MJ_shade")
