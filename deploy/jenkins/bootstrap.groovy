import com.cloudbees.hudson.plugins.folder.computed.PeriodicFolderTrigger
import com.cloudbees.plugins.credentials.CredentialsScope
import com.cloudbees.plugins.credentials.SystemCredentialsProvider
import com.cloudbees.plugins.credentials.domains.Domain
import com.cloudbees.plugins.credentials.impl.UsernamePasswordCredentialsImpl
import groovy.json.JsonOutput
import hudson.model.Node
import hudson.slaves.DumbSlave
import hudson.slaves.EnvironmentVariablesNodeProperty
import hudson.slaves.JNLPLauncher
import jenkins.branch.BranchSource
import jenkins.model.Jenkins
import jenkins.scm.impl.trait.WildcardSCMHeadFilterTrait
import org.jenkinsci.plugins.github_branch_source.BranchDiscoveryTrait
import org.jenkinsci.plugins.github_branch_source.GitHubSCMSource
import org.jenkinsci.plugins.github_branch_source.OriginPullRequestDiscoveryTrait
import org.jenkinsci.plugins.workflow.multibranch.WorkflowBranchProjectFactory
import org.jenkinsci.plugins.workflow.multibranch.WorkflowMultiBranchProject

// CONFIG_INSERTION
def instance = Jenkins.get()
def store = SystemCredentialsProvider.getInstance().getStore()
def credential = new UsernamePasswordCredentialsImpl(
    CredentialsScope.GLOBAL, 'cassian-github', 'Cassian repository checkout and release',
    config.githubUser, config.githubToken)
def existing = store.getCredentials(Domain.global()).find { it.id == 'cassian-github' }
if (existing) {
    store.updateCredentials(Domain.global(), existing, credential)
} else {
    store.addCredentials(Domain.global(), credential)
}

def agent = instance.getNode('cassian-local')
if (!agent) {
    def launcher = new JNLPLauncher()
    launcher.setWebSocket(true)
    agent = new DumbSlave('cassian-local', config.agentDir, launcher)
    agent.setNumExecutors(1)
    agent.setMode(Node.Mode.EXCLUSIVE)
    agent.setLabelString('cassian-local')
    agent.getNodeProperties().add(new EnvironmentVariablesNodeProperty(
        new EnvironmentVariablesNodeProperty.Entry('PATH+LOCAL', config.toolPath)))
    instance.addNode(agent)
}

if (config.buildNetwork) {
    def environment = agent.getNodeProperties().get(EnvironmentVariablesNodeProperty.class)
    if (!environment) {
        environment = new EnvironmentVariablesNodeProperty()
        agent.getNodeProperties().add(environment)
    }
    environment.getEnvVars().put('CASSIAN_DOCKER_BUILD_NETWORK', config.buildNetwork)
    agent.save()
}

def project = instance.getItem('cassian')
if (project && !(project instanceof WorkflowMultiBranchProject)) {
    throw new IllegalStateException('Existing cassian job is not a Multibranch Pipeline')
}
if (!project) {
    project = instance.createProject(WorkflowMultiBranchProject, 'cassian')
}
def source = new GitHubSCMSource('arnavsx3', 'cassian')
source.setId('cassian-github-source')
source.setCredentialsId('cassian-github')
source.setTraits([
    new BranchDiscoveryTrait(1),
    new OriginPullRequestDiscoveryTrait(1),
    new WildcardSCMHeadFilterTrait('main PR-*', '')
])
project.getSourcesList().replaceBy([new BranchSource(source)])
def factory = new WorkflowBranchProjectFactory()
factory.setScriptPath('Jenkinsfile')
project.setProjectFactory(factory)
project.addTrigger(new PeriodicFolderTrigger('2m'))
project.save()
project.scheduleBuild2(0)
println 'CASSIAN_SETUP=' + JsonOutput.toJson([
    agentSecret: agent.toComputer().getJnlpMac(),
    jobUrl: project.getUrl()
])
