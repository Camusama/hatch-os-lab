"""主 agent 的全部工具。每个的性质写在它自己的 @spec.declare 里；没声明的按「对外」过闸。"""
from agent.tools import control, dispatching, files, forks, home, orders, peers, sandbox, spec, voice

TOOLS = spec.arm([
    orders.check_order, peers.ask_peer, peers.message_peer,
    sandbox.sandbox_exec, sandbox.save_skill, sandbox.run_skill, sandbox.list_skills,
    voice.voice_agent,
    sandbox.create_checkpoint, sandbox.list_checkpoints, sandbox.restore_checkpoint,
    forks.fork_sandbox, forks.list_forks, forks.drop_fork,
    home.list_home_skills, home.load_skill, home.fetch_url, home.search_memory,
    files.list_files, files.read_file, files.write_file, files.edit_file, files.delete_file,
    dispatching.spawn_subconversation, dispatching.check_subconversations,
    dispatching.message_subconversation, dispatching.continue_subconversation,
    dispatching.answer_subconversation, dispatching.ask_requester,
    dispatching.list_custom_agents, dispatching.stop_subconversation,
    dispatching.list_teammates, dispatching.reset_teammate,
    control.set_thread_level, control.get_thread_level, control.switch_compute, control.run_routine_now])
