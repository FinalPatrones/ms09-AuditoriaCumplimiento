# Calidad de ms09 en local. Lo mismo corre en GitHub Actions en los PR hacia
# main (.github/workflows/calidad.yml).
#   make calidad       compileall + Ruff + Pylint + pruebas con cobertura >= 80 %
#   make lint          solo compilación y linters (Ruff + Pylint)
#   make pruebas       pruebas con cobertura (las de Elasticsearch real se saltan sin ELASTICSEARCH_URL_PRUEBAS)

PY ?= python

.PHONY: calidad lint compile ruff pylint pruebas

calidad: lint pruebas

lint: compile ruff pylint

compile:
	$(PY) -m compileall -q config auditoria cumplimiento

ruff:
	$(PY) -m ruff check .

pylint:
	$(PY) -m pylint config auditoria cumplimiento --ignore=tests,migrations

pruebas:
	$(PY) -m coverage run manage.py test
	$(PY) -m coverage report
