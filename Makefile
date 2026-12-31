.PHONY: run test validate docker-build k8s-dev k8s-prod k8s-delete

run:
	python3 -m app.server

test:
	python3 -m unittest discover -s tests -v

validate:
	python3 scripts/validate_manifests.py

docker-build:
	docker build -t task-api:1.0.0 .

k8s-dev:
	kubectl apply -k k8s/overlays/dev

k8s-prod:
	kubectl apply -k k8s/overlays/prod

k8s-delete:
	kubectl delete -k k8s/overlays/prod
