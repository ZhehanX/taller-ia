"""The default rubric in the wizard's other languages (X27). The English one
is evaluation.DEFAULT_RUBRIC; these say the same, level by level, with the
same weights and scores. The setup page offers the one in the teacher's
language, and any of them through "Reset to the default rubric"."""


def _rubric(title, criteria):
    weights = (25, 25, 20, 30)
    scores = (4, 3, 2, 1)
    return {"title": title, "criteria": [
        {"name": name, "weight": w, "description": description,
         "levels": [{"label": label, "score": s, "description": d}
                    for s, (label, d) in zip(scores, levels)]}
        for w, (name, description, levels) in zip(weights, criteria)]}


ES = _rubric("Taller de IA — rúbrica formativa", [
    ("Instrucciones",
     "Las instrucciones dicen para qué sirve el asistente, cómo debe responder y qué no debe hacer.",
     [("Excelente", "Propósito, tono y límites claros, y la conversación los pone a prueba."),
      ("Bien", "Propósito y tono claros; faltan en parte los límites."),
      ("Básico", "Solo un propósito general."),
      ("Ausente", "No hay instrucciones utilizables.")]),
    ("Fuentes",
     "El documento se usa a propósito, entero o como fragmentos buscados, y el estudiante sabe "
     "distinguir cuándo una respuesta sale de él.",
     [("Excelente", "La conversación hace la misma pregunta con la base de conocimiento activada y "
                    "desactivada, y la reflexión explica la diferencia."),
      ("Bien", "La conversación usa el documento y la reflexión menciona su efecto."),
      ("Básico", "Hay un documento adjunto, pero ni la conversación ni la reflexión comprueban su efecto."),
      ("Ausente", "No hay documento.")]),
    ("Herramientas",
     "Las herramientas se eligen por un motivo, y el estudiante entiende que una llamada a una "
     "herramienta es texto que escribe el modelo.",
     [("Excelente", "En la conversación se llama a una herramienta por un motivo, y la reflexión "
                    "describe la llamada que escribió el modelo y el resultado que recibió."),
      ("Bien", "Se elige una herramienta adecuada y se llama en la conversación."),
      ("Básico", "Se selecciona una herramienta pero nunca se llama."),
      ("Ausente", "No hay herramientas, y la reflexión no habla de ellas.")]),
    ("Reflexión",
     "La reflexión explica qué recibió realmente el asistente y qué cambiaría el estudiante.",
     [("Excelente", "Nombra cosas concretas que recibió el asistente (instrucciones, fragmentos, "
                    "resultados de herramientas, lo que quedó fuera) y propone cambios concretos."),
      ("Bien", "Describe lo que se recibió y algunos cambios."),
      ("Básico", "Solo afirmaciones generales."),
      ("Ausente", "No hay reflexión.")]),
])

CA = _rubric("Taller d'IA — rúbrica formativa", [
    ("Instruccions",
     "Les instruccions diuen per a què serveix l'assistent, com ha de respondre i què no ha de fer.",
     [("Excel·lent", "Propòsit, to i límits clars, i la conversa els posa a prova."),
      ("Bé", "Propòsit i to clars; hi falten en part els límits."),
      ("Bàsic", "Només un propòsit general."),
      ("Absent", "No hi ha instruccions utilitzables.")]),
    ("Fonts",
     "El document s'usa a posta, sencer o com a fragments cercats, i l'estudiant sap distingir "
     "quan una resposta en surt.",
     [("Excel·lent", "La conversa fa la mateixa pregunta amb la base de coneixement activada i "
                     "desactivada, i la reflexió n'explica la diferència."),
      ("Bé", "La conversa fa servir el document i la reflexió n'esmenta l'efecte."),
      ("Bàsic", "Hi ha un document adjunt, però ni la conversa ni la reflexió en comproven l'efecte."),
      ("Absent", "No hi ha document.")]),
    ("Eines",
     "Les eines s'escullen per un motiu, i l'estudiant entén que una crida a una eina és text "
     "que escriu el model.",
     [("Excel·lent", "A la conversa es crida una eina per un motiu, i la reflexió descriu la crida "
                     "que va escriure el model i el resultat que va rebre."),
      ("Bé", "S'escull una eina adequada i es crida a la conversa."),
      ("Bàsic", "Se selecciona una eina però no es crida mai."),
      ("Absent", "No hi ha eines, i la reflexió no en parla.")]),
    ("Reflexió",
     "La reflexió explica què va rebre realment l'assistent i què canviaria l'estudiant.",
     [("Excel·lent", "Anomena coses concretes que va rebre l'assistent (instruccions, fragments, "
                     "resultats d'eines, el que va quedar fora) i proposa canvis concrets."),
      ("Bé", "Descriu el que es va rebre i alguns canvis."),
      ("Bàsic", "Només afirmacions generals."),
      ("Absent", "No hi ha reflexió.")]),
])

EU = _rubric("AA tailerra — errubrika formatiboa", [
    ("Jarraibideak",
     "Jarraibideek esaten dute zertarako den laguntzailea, nola erantzun behar duen eta zer ez "
     "duen egin behar.",
     [("Bikaina", "Helburu, tonu eta muga argiak, eta elkarrizketak proban jartzen ditu."),
      ("Ona", "Helburu eta tonu argiak; mugak neurri batean falta dira."),
      ("Oinarrizkoa", "Helburu orokor bat besterik ez."),
      ("Falta da", "Ez dago jarraibide erabilgarririk.")]),
    ("Iturriak",
     "Dokumentua nahita erabiltzen da, osorik edo bilatutako zatien bidez, eta ikasleak badaki "
     "noiz datorren erantzun bat handik.",
     [("Bikaina", "Elkarrizketan galdera bera egiten da ezagutza-basea aktibatuta eta desaktibatuta, "
                  "eta hausnarketak aldea azaltzen du."),
      ("Ona", "Elkarrizketak dokumentua erabiltzen du eta hausnarketak haren eragina aipatzen du."),
      ("Oinarrizkoa", "Dokumentu bat erantsita dago, baina ez elkarrizketak ez hausnarketak ez dute "
                      "haren eragina egiaztatzen."),
      ("Falta da", "Ez dago dokumenturik.")]),
    ("Tresnak",
     "Tresnak arrazoi batengatik aukeratzen dira, eta ikasleak ulertzen du tresna-dei bat ereduak "
     "idazten duen testua dela.",
     [("Bikaina", "Elkarrizketan tresna bat deitzen da arrazoi batengatik, eta hausnarketak "
                  "deskribatzen ditu ereduak idatzitako deia eta jasotako emaitza."),
      ("Ona", "Tresna egoki bat aukeratzen da eta elkarrizketan deitzen da."),
      ("Oinarrizkoa", "Tresna bat hautatzen da baina ez da inoiz deitzen."),
      ("Falta da", "Ez dago tresnarik, eta hausnarketak ez ditu aipatzen.")]),
    ("Hausnarketa",
     "Hausnarketak azaltzen du zer jaso zuen benetan laguntzaileak eta zer aldatuko lukeen ikasleak.",
     [("Bikaina", "Laguntzaileak jasotako gauza zehatzak aipatzen ditu (jarraibideak, zatiak, "
                  "tresnen emaitzak, kanpoan geratu zena) eta aldaketa zehatzak proposatzen ditu."),
      ("Ona", "Jasotakoa eta aldaketa batzuk deskribatzen ditu."),
      ("Oinarrizkoa", "Baieztapen orokorrak besterik ez."),
      ("Falta da", "Ez dago hausnarketarik.")]),
])
