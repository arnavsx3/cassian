pipeline {
    agent { label 'cassian-local' }

    options {
        skipDefaultCheckout(true)
        disableConcurrentBuilds()
        timestamps()
    }

    parameters {
        booleanParam(name: 'RELEASE_ENABLED', defaultValue: true,
            description: 'Publish images and update the Argo CD release snapshot on main.')
        string(name: 'AWS_REGION', defaultValue: 'us-east-1', description: 'ECR region.')
        string(name: 'ECR_API_REPOSITORY', defaultValue: 'cassian-api', description: 'Existing API ECR repository.')
        string(name: 'ECR_WORKER_REPOSITORY', defaultValue: 'cassian-worker', description: 'Existing worker ECR repository.')
        string(name: 'HELM_VALUES_FILE', defaultValue: 'charts/cassian/values-cassian-demo.yaml',
            description: 'Non-secret values for the target environment.')
        string(name: 'GITHUB_CREDENTIALS_ID', defaultValue: 'cassian-github',
            description: 'Jenkins username/token credential with repository write access.')
    }

    stages {
        stage('Checkout') {
            steps {
                script {
                    def source = checkout scm
                    env.SOURCE_COMMIT = source.GIT_COMMIT
                    env.RELEASE_ONLY_CHANGE = sh(returnStatus: true,
                        script: 'bash ci/is-release-commit.sh') == 0 ? 'true' : 'false'
                    if (env.RELEASE_ONLY_CHANGE == 'true') {
                        echo 'Jenkins release snapshot only; CI and image publication skipped.'
                    }
                }
            }
        }

        stage('Install dependencies') {
            when { expression { env.RELEASE_ONLY_CHANGE != 'true' } }
            steps {
                sh 'uv sync --all-groups --frozen'
            }
        }

        stage('Lint') {
            when { expression { env.RELEASE_ONLY_CHANGE != 'true' } }
            steps {
                sh 'uv run ruff check .'
            }
        }

        stage('Test') {
            when { expression { env.RELEASE_ONLY_CHANGE != 'true' } }
            environment {
                AWS_ACCESS_KEY_ID = 'test'
                AWS_SECRET_ACCESS_KEY = 'test'
                AWS_SESSION_TOKEN = 'test'
                AWS_EC2_METADATA_DISABLED = 'true'
            }
            steps {
                sh 'uv run pytest --junitxml=test-results.xml'
            }
            post {
                always {
                    junit 'test-results.xml'
                }
            }
        }

        stage('Validate Helm') {
            when { expression { env.RELEASE_ONLY_CHANGE != 'true' } }
            steps {
                sh '''
                    set -eu
                    helm lint charts/cassian
                    helm template cassian charts/cassian --namespace cassian > /dev/null
                    helm template cassian charts/cassian --namespace cassian --values charts/cassian/values-demo.yaml > /dev/null
                    helm template cassian charts/cassian --namespace cassian --values charts/cassian/values-production.yaml > /dev/null
                    helm lint charts/cassian --values charts/cassian/values-production.yaml --values "$HELM_VALUES_FILE"
                    helm template cassian charts/cassian --namespace cassian --values charts/cassian/values-production.yaml --values "$HELM_VALUES_FILE" > /dev/null
                '''
            }
        }

        stage('Release') {
            when {
                allOf {
                    branch 'main'
                    expression { params.RELEASE_ENABLED }
                    expression { env.RELEASE_ONLY_CHANGE != 'true' }
                }
            }
            stages {
                stage('Build images') {
                    steps {
                        script {
                            def account = sh(returnStdout: true,
                                script: 'aws sts get-caller-identity --region "$AWS_REGION" --query Account --output text').trim()
                            env.ECR_REGISTRY = "${account}.dkr.ecr.${params.AWS_REGION}.amazonaws.com"
                            env.API_REPOSITORY = "${env.ECR_REGISTRY}/${params.ECR_API_REPOSITORY}"
                            env.WORKER_REPOSITORY = "${env.ECR_REGISTRY}/${params.ECR_WORKER_REPOSITORY}"
                        }
                        sh '''
                            set -eu
                            test -f "$HELM_VALUES_FILE"
                            docker build --file docker/api.Dockerfile --tag "$API_REPOSITORY:$SOURCE_COMMIT" .
                            docker build --file docker/worker.Dockerfile --tag "$WORKER_REPOSITORY:$SOURCE_COMMIT" .
                        '''
                    }
                }

                stage('Scan images') {
                    steps {
                        sh '''
                            set -eu
                            trivy image --image-src docker --scanners vuln --severity HIGH,CRITICAL --ignore-unfixed --exit-code 1 "$API_REPOSITORY:$SOURCE_COMMIT"
                            trivy image --image-src docker --scanners vuln --severity HIGH,CRITICAL --ignore-unfixed --exit-code 1 "$WORKER_REPOSITORY:$SOURCE_COMMIT"
                        '''
                    }
                }

                stage('Publish images') {
                    steps {
                        sh '''
                            set -eu
                            DOCKER_CONFIG=$(mktemp -d)
                            export DOCKER_CONFIG
                            trap 'rm -rf "$DOCKER_CONFIG"' EXIT
                            aws ecr get-login-password --region "$AWS_REGION" | docker login --username AWS --password-stdin "$ECR_REGISTRY"
                            docker push "$API_REPOSITORY:$SOURCE_COMMIT"
                            docker push "$WORKER_REPOSITORY:$SOURCE_COMMIT"
                        '''
                        script {
                            env.API_DIGEST = sh(returnStdout: true, script: '''
                                aws ecr describe-images --region "$AWS_REGION" --repository-name "$ECR_API_REPOSITORY" \
                                    --image-ids "imageTag=$SOURCE_COMMIT" --query 'imageDetails[0].imageDigest' --output text
                            ''').trim()
                            env.WORKER_DIGEST = sh(returnStdout: true, script: '''
                                aws ecr describe-images --region "$AWS_REGION" --repository-name "$ECR_WORKER_REPOSITORY" \
                                    --image-ids "imageTag=$SOURCE_COMMIT" --query 'imageDetails[0].imageDigest' --output text
                            ''').trim()
                        }
                    }
                }

                stage('Update Argo CD release') {
                    steps {
                        withCredentials([gitUsernamePassword(credentialsId: params.GITHUB_CREDENTIALS_ID,
                            gitToolName: 'Default')]) {
                            sh 'bash ci/promote-release.sh'
                        }
                    }
                }
            }
        }
    }
}
