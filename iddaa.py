"""İddaa (Türkiye'nin yasal bahis oyunu) oranları.

iddaa.com'un herkese açık program servisinden yaklaşan maçların oranları ve
MBS (kuponda en az kaç maç gerektiği) alınır. Bu oranlar iki işe yarar:
maçın beklenen golleri piyasa bilgisi olarak onlardan çözülür ve sayfada
programın adil oranının yanında gösterilir.

Servis belgelenmiş bir API değildir; biçimi değişirse bu modül boş döner ve
program diğer kaynaklarla çalışmaya devam eder.
"""
import json
import os
import time
import urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo

import piyasa
import tahmin as T

MACLAR = "https://sportsbookv2.iddaa.com/sportsbook/events?st=1&type=0&version=0"
LIGLER = "https://sportsbookv2.iddaa.com/sportsbook/competitions"
ONBELLEK_SN = 3600

# İddaa'daki lig adı -> programdaki lig kodu
LIG_ADI = {
    "Türkiye Süper Lig": "T1", "İngiltere Premier Lig": "E0", "İngiltere Championship": "E1",
    "İngiltere 1. Lig": "E2", "İngiltere 2. Lig": "E3", "İskoçya Premiership": "SC0",
    "Almanya Bundesliga": "D1", "Almanya 2. Bundesliga": "D2", "İtalya Serie A": "I1",
    "İtalya Serie B": "I2", "İspanya La Liga": "SP1", "İspanya La Liga 2": "SP2",
    "Fransa Ligue 1": "F1", "Fransa Ligue 2": "F2", "Hollanda Eredivisie": "N1",
    "Belçika Pro Lig": "B1", "Portekiz Premier Lig": "P1", "Yunanistan Süper Lig": "G1",
    "UEFA Şampiyonlar Ligi": "CL", "UEFA Avrupa Ligi": "EL", "UEFA Konferans Ligi": "ECL",
}
# İddaa'daki takım adı -> veri kaynağındaki ad (benzerlikle bulunamayanlar)
TAKIM_ADI = {
    "AE Kifisia FC": "Kifisia", "Dundee Utd": "Dundee United", "O.H. Leuven": "Oud-Heverlee Leuven",
    "Union Saint Gilloise": "St. Gilloise", "Queens Park Rangers": "QPR", "Wolverhampton": "Wolves",
    "MK Dons": "Milton Keynes Dons", "Kopenhag": "F.C. København", "Kuopion": "KuPS Kuopio",
    "Kızıl Yıldız": "Red Star Belgrade", "Zalgiris Kaunas": "Kauno Zalgiris", "Marsilya": "Marseille",
    "PSV": "PSV Eindhoven", "N. Madeira": "Nacional", "Sporting Lizbon": "Sp Lisbon",
    "Cenova": "Genoa", "K Almaty": "Kairat Almaty", "Un. Craiova": "Universitatea Craiova", "Karabağ": "FK Qarabag", "Dinamo Kiev": "Dynamo Kyiv",
    "Bodo Glimt": "Bodo/Glimt", "Inter": "Inter", "Inter Club De Escaldes": "Inter D'Escaldes",
}

X = {"0": "X"}

# "tür_alt tür" -> [programdaki pazar adı kalıbı, seçenek adı çevirisi]
# Çeviri: None (aynen), "x0" ('0' -> 'X'; '1/0' -> '1/X'), "msile" ('0 ve Alt' -> 'X ve Alt')
# ya da doğrudan bir eşleme sözlüğü. Bu tablo sayfaya da gömülür: tarayıcı canlı oranları
# aynı kuralla çözer.
PAZARLAR = {
    "1_1": ["Maç Sonucu (1X2)", "x0"],
    "2_101": ["%s Gol Alt/Üst", None],
    "2_89": ["Karşılıklı Gol", None],
    "2_60": ["İlk Yarı %s Alt/Üst", None],
    "2_6": ["En Çok Gol Olacak Yarı", {"1.": "1. Yarı", "2.": "2. Yarı"}],
    "2_90": ["İlk Yarı / Maç Sonucu", "x0"],
    "2_7": ["Maç Sonucu + %s Gol", "msile"],
    "2_698": ["Maç Sonucu + Karşılıklı Gol", "msile"],
    "2_69": ["Ev Sahibi Her İki Yarıyı Kazanır", None],
    "2_72": ["Deplasman Her İki Yarıyı Kazanır", None],
    "2_48": ["Korner %s Alt/Üst", None],
    "2_92": ["Çifte Şans", {"1 ve 0": "1X", "1 ve 2": "12", "0 ve 2": "X2"}],
    "2_91": ["Tek/Çift", None],
    "2_4": ["Toplam Gol Aralığı", None],
    "2_603": ["Ev Sahibi %s Gol Alt/Üst", None],
    "2_604": ["Deplasman %s Gol Alt/Üst", None],
    "2_722": ["Ev Sahibi İlk Yarı %s Gol Alt/Üst", None],
    "2_723": ["Deplasman İlk Yarı %s Gol Alt/Üst", None],
    "2_88": ["1. Yarı Sonucu", "x0"],
    "2_36": ["2. Yarı Sonucu", "x0"],
    "2_720": ["1. Yarı Karşılıklı Gol", None],
    "2_699": ["1. Yarı Sonucu + 1. Yarı Karşılıklı Gol", "msile"],
}


def _secenek_adi(cevir, ad):
    if cevir is None:
        return ad
    if cevir == "x0":
        return "/".join(X.get(p, p) for p in ad.split("/"))
    if cevir == "msile":
        bas, ayrac, son = ad.partition(" ve ")
        return X.get(bas, bas) + ayrac + son
    return cevir.get(ad, ad)


# İddaa'daki ad -> programdaki ad sözlüğü. Her üretimde görülen adlar eklenir ve depoda
# saklanır; sayfa, üretimden sonra İddaa programına giren maçları bununla tanır.
ADLAR_DOSYASI = os.path.join(os.path.dirname(os.path.abspath(__file__)), "iddaa_adlar.json")
SOZLUK = {"ligler": {}, "adlar": {}}
try:
    with open(ADLAR_DOSYASI, encoding="utf-8") as _f:
        SOZLUK["adlar"] = json.load(_f)
except (OSError, ValueError):
    pass


def sozlugu_kaydet():
    with open(ADLAR_DOSYASI, "w", encoding="utf-8") as f:
        json.dump(SOZLUK["adlar"], f, ensure_ascii=False, indent=0, sort_keys=True)


def _getir(url, dosya):
    os.makedirs(T.ONBELLEK, exist_ok=True)
    yol = os.path.join(T.ONBELLEK, dosya)
    if os.path.exists(yol) and time.time() - os.path.getmtime(yol) < ONBELLEK_SN:
        with open(yol, encoding="utf-8") as f:
            return json.load(f)
    try:
        istek = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(istek, timeout=60) as yanit:
            veri = json.loads(yanit.read())
        if not veri.get("isSuccess"):
            raise ValueError("isSuccess değil")
    except Exception as hata:
        print("iddaa: %s alınamadı (%s)" % (dosya, hata))
        if os.path.exists(yol):
            with open(yol, encoding="utf-8") as f:
                return json.load(f)
        return None
    with open(yol, "w", encoding="utf-8") as f:
        json.dump(veri, f)
    return veri


def _esle(ad, takimlar):
    """İddaa takım adını ligin takım listesinde bul (yeterince benzemiyorsa None)."""
    if ad in TAKIM_ADI:
        return TAKIM_ADI[ad] if TAKIM_ADI[ad] in takimlar else None
    en = max(takimlar, key=lambda t: T.benzerlik(ad, t))
    return en if T.benzerlik(ad, en) >= 0.72 else None


def _pazarlar(olay):
    """Olayın oranları: {pazar adı: {seçenek: oran}} ve pazar bazında MBS."""
    oranlar, mbs = {}, {}
    for m in olay.get("m", []):
        tanim = PAZARLAR.get("%s_%s" % (m.get("t"), m.get("st")))
        if not tanim:
            continue
        kalip, cevir = tanim
        baslik = kalip % m["sov"] if "%s" in kalip else kalip
        if "%s" in kalip and not m.get("sov"):
            continue
        secenekler = {}
        for o in m.get("o", []):
            # "wodd" standart İddaa oranıdır (bayiler ve bütün yasal siteler); "odd" yalnızca
            # iddaa.com'a özel, biraz daha yüksek "Kral Oran"dır. Standart oran esas alınır.
            try:
                oran = float(o["wodd"] if o.get("wodd") is not None else o["odd"])
            except (KeyError, TypeError, ValueError):
                continue
            if oran > 1.0:                      # 1,00 "bu seçenek oynanamaz" demek
                secenekler[_secenek_adi(cevir, o["n"])] = oran
        if secenekler:
            oranlar[baslik] = secenekler
            mbs[baslik] = m.get("mbc") or olay.get("mbc") or 1
    return oranlar, mbs


def _beklenen_gol(oranlar):
    """Oranlardan piyasanın beklediği goller: (ev, deplasman, ilk yarı toplamı).
    Maç sonucu ve gol alt/üst yoksa (None, None, None); ilk yarı oranı yoksa üçüncüsü None."""
    ms = oranlar.get("Maç Sonucu (1X2)", {})
    x = piyasa.paysiz(ms.get("1"), ms.get("X"), ms.get("2"))
    if not x:
        return None, None, None
    ilk = None
    for cizgi in ("1.5", "0.5"):
        au = oranlar.get("İlk Yarı %s Alt/Üst" % cizgi, {})
        g = piyasa.paysiz(au.get("Üst"), au.get("Alt"))
        if g:
            ilk = piyasa.toplam_coz(g[0], float(cizgi))
            break
    for cizgi in ("2.5", "3.5", "1.5"):
        au = oranlar.get("%s Gol Alt/Üst" % cizgi, {})
        g = piyasa.paysiz(au.get("Üst"), au.get("Alt"))
        if g:
            return piyasa.lamda_coz(x[0], x[2], g[0], float(cizgi)) + (ilk,)
    return None, None, None


def yaklasan(lig_takimlari):
    """Yaklaşan maçların İddaa oranları.

    lig_takimlari: {lig kodu: [takım adları]} (programın tanıdığı adlar)
    Döner: {(lig, ev, dep): {"an": başlama anı (epoch sn), "gol": (ev, dep, ilk yarı toplamı) beklenen gol,
            "mbs": maç sonucu pazarının MBS'i, "oran": {pazar: {seçenek: oran}},
            "pazar_mbs": {pazar: MBS}}}, eşleşmeyen takım adları
    """
    maclar, ligler = _getir(MACLAR, "iddaa_maclar.json"), _getir(LIGLER, "iddaa_ligler.json")
    if not maclar or not ligler:
        return {}, []
    try:
        lig_kodu = {c["i"]: LIG_ADI[c["n"]] for c in ligler["data"]
                    if c.get("si") == "1" and c.get("n") in LIG_ADI}
        olaylar = maclar["data"]["events"]
    except (KeyError, TypeError):
        return {}, []
    sonuc, eslesmeyen = {}, []
    simdi = time.time()
    SOZLUK["ligler"] = {str(ci): kod for ci, kod in lig_kodu.items() if kod in lig_takimlari}
    adlar = SOZLUK["adlar"]
    for o in olaylar:
        kod = lig_kodu.get(o.get("ci"))
        if not kod or kod not in lig_takimlari or o.get("sid") != 1 or o.get("d", 0) < simdi:
            continue
        ev, dep = _esle(o["hn"], lig_takimlari[kod]), _esle(o["an"], lig_takimlari[kod])
        if not ev or not dep or ev == dep:
            eslesmeyen.append((kod, o["hn"], o["an"]))
            continue
        adlar.setdefault(kod, {}).update({o["hn"]: ev, o["an"]: dep})
        oranlar, pazar_mbs = _pazarlar(o)
        if not oranlar:
            continue
        sonuc[(kod, ev, dep)] = {
            "an": int(o["d"]), "gol": _beklenen_gol(oranlar), "oran": oranlar, "id": o.get("i"),
            "mbs": pazar_mbs.get("Maç Sonucu (1X2)", o.get("mbc") or 1), "pazar_mbs": pazar_mbs,
        }
    return sonuc, eslesmeyen


def birlestir(yaklasan_mac, lig_takimlari):
    """İddaa oranlarını yaklaşan maç sözlüğüne işler: İddaa'da olan maçta beklenen
    goller ve başlama saati oradan alınır. Döner: İddaa sözlüğü (bkz. yaklasan)."""
    oranlar, eslesmeyen = yaklasan(lig_takimlari)
    for anahtar, o in oranlar.items():
        if o["gol"][0] is not None:
            gun = datetime.fromtimestamp(o["an"], ZoneInfo("Europe/Istanbul")).date()
            yaklasan_mac[anahtar] = (gun, o["gol"][0], o["gol"][1], o["an"], o["gol"][2])
    sozlugu_kaydet()
    print("iddaa: %d maç eşleşti" % len(oranlar) +
          (", eşleşmeyen: %s" % eslesmeyen if eslesmeyen else ""))
    return oranlar
