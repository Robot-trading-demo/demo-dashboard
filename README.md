Quantitative & Multi-Agent Trading System

Architecture logicielle modulaire orientée exécution quantitative, analyse multi-agents, apprentissage continu et supervision temps réel.

Architecture globale

Moteur d'exécution & supervision (Worker) : boucle asynchrone/threadée orchestrant l'analyse de marché, la gestion du risque, le routage d'ordres, la mesure de slippage, la journalisation rotative et l'exposition d'une API REST (Flask).

Couche API, RAG & Orchestration (Gateway) : service FastAPI exposant des endpoints de monitoring et d'évaluation, un serveur d'outils standardisé (MCP / SSE), un graphe d'agents avec mémoire (LangGraph) et l'intégration de bases vectorielles / graphes (Qdrant, Neo4j).

Interface de supervision (Dashboard) : application interactive (Streamlit) dédiée à la visualisation multi-poches, au suivi des positions, à l'analyse des performances nettes de frais, à l'inspection des régimes/observations et aux contrôles opérationnels.

Domaines techniques couverts

Ingénierie Python & Concurrence : architecture multi-threads, synchronisation par verrous (threading.Lock), sérialisation JSON/JSONL, gestion d'environnement et configuration par variables/secrets.

Intégration de marchés & exécution : connexion aux APIs de courtage et de données de marché (REST & SDK), gestion des ordres, contrôle de slippage, filtrage d'impulsions et de liquidité/poussières, et prise en compte des frais de transaction.

Systèmes multi-agents & décision quantitative : évaluation multicritères (momentum, volatilité/ATR, régimes de marché, corrélations inter-marchés, seuils dynamiques, garde-fous anti-perte et suivi de cycles).

Apprentissage & évaluation : suivi d'efficacité des signaux, analyse des cas hors-exécution (shadow/observations), évaluation post-clôture et boucles de ré-entraînement planifiées.

Observabilité, fiabilité & MLOps : logs rotatifs multi-flux, suivi de latence HTTP, alertes critiques multi-canaux, mécanismes de repli/dégradation gracieuse, sauvegardes et contrôles de sécurité (kill-switch).