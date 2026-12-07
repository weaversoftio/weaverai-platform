import { useEffect, useState } from 'react'
import {
  createAssistantTask,
  deleteAssistantTask,
  listAssistantTasks,
  updateAssistantTask,
} from '@/services/api'
import type { AssistantTask } from '@/types/domain'
import { useAssistant } from '@/contexts/AssistantContext'
import { useConfirm } from '@/components/ConfirmDialog/ConfirmDialog'
import { getErrorMessage } from '@/utils/errors'

type IntervalUnit = 'minutes' | 'hours'

const UNIT_SECONDS: Record<IntervalUnit, number> = {
  minutes: 60,
  hours: 3600,
}

/** Human-readable cadence, e.g. "every 5 min" / "every 2 hr". Picks whichever
 * unit divides evenly, falling back to minutes with one decimal. */
function formatInterval(intervalSeconds: number): string {
  if (intervalSeconds % 3600 === 0) {
    const hours = intervalSeconds / 3600
    return `every ${hours} hr${hours === 1 ? '' : 's'}`
  }
  const minutes = intervalSeconds / 60
  return `every ${Number(minutes.toFixed(1))} min`
}

function formatTimestamp(value: string | null): string {
  if (!value) return '—'
  try {
    return new Date(value).toLocaleString()
  } catch {
    return value
  }
}

/** Standing background tasks: a prompt that re-fires into its own dedicated
 * conversation on an interval, independent of any open chat -- see backend
 * `AssistantTask` / `POST/GET/PUT/DELETE /api/assistant/tasks[/{id}]`. */
const TasksTab = () => {
  const { selectConversation, open } = useAssistant()
  const confirm = useConfirm()

  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [tasks, setTasks] = useState<AssistantTask[]>([])
  const [busyId, setBusyId] = useState<number | null>(null)
  const [actionError, setActionError] = useState<string | null>(null)

  const [name, setName] = useState('')
  const [prompt, setPrompt] = useState('')
  const [intervalValue, setIntervalValue] = useState(5)
  const [intervalUnit, setIntervalUnit] = useState<IntervalUnit>('minutes')
  const [creating, setCreating] = useState(false)
  const [createError, setCreateError] = useState<string | null>(null)

  const load = () => {
    setLoadError(null)
    return listAssistantTasks()
      .then((rows) => setTasks(rows))
      .catch((error) => {
        setLoadError(getErrorMessage(error, 'Failed to load standing tasks.'))
      })
  }

  useEffect(() => {
    setLoading(true)
    load().finally(() => setLoading(false))
  }, [])

  const handleCreate = async () => {
    if (!name.trim() || !prompt.trim() || intervalValue <= 0) return
    setCreating(true)
    setCreateError(null)
    try {
      await createAssistantTask({
        name: name.trim(),
        prompt: prompt.trim(),
        interval_seconds: Math.round(
          intervalValue * UNIT_SECONDS[intervalUnit],
        ),
      })
      setName('')
      setPrompt('')
      setIntervalValue(5)
      setIntervalUnit('minutes')
      load()
    } catch (error) {
      setCreateError(getErrorMessage(error, 'Failed to create the task.'))
    } finally {
      setCreating(false)
    }
  }

  const handleToggleEnabled = async (task: AssistantTask) => {
    setBusyId(task.id)
    setActionError(null)
    try {
      const updated = await updateAssistantTask(task.id, {
        enabled: !task.enabled,
      })
      setTasks((prev) => prev.map((t) => (t.id === task.id ? updated : t)))
    } catch (error) {
      setActionError(getErrorMessage(error, 'Failed to update the task.'))
    } finally {
      setBusyId(null)
    }
  }

  const handleDelete = async (task: AssistantTask) => {
    const ok = await confirm({
      title: `Delete task "${task.name}"?`,
      message:
        'This revokes its background service token and stops future runs. Its conversation history is kept.',
      confirmLabel: 'Delete',
      danger: true,
    })
    if (!ok) return
    setBusyId(task.id)
    setActionError(null)
    try {
      await deleteAssistantTask(task.id)
      setTasks((prev) => prev.filter((t) => t.id !== task.id))
    } catch (error) {
      setActionError(getErrorMessage(error, 'Failed to delete the task.'))
    } finally {
      setBusyId(null)
    }
  }

  const handleOpenChat = (task: AssistantTask) => {
    selectConversation(task.conversation_id)
    open()
  }

  if (loading) {
    return <div className="assistant-settings-status">Loading…</div>
  }

  if (loadError) {
    return (
      <div className="assistant-settings-status assistant-error">
        {loadError}
      </div>
    )
  }

  return (
    <div className="assistant-settings-body">
      <p className="assistant-settings-status">
        Standing tasks re-post a prompt into their own dedicated conversation on
        an interval, independent of any open chat. Mutating tool calls a task
        attempts still stop for your approval like any other assistant action —
        they never execute unattended.
      </p>

      {actionError && (
        <div className="assistant-settings-status assistant-error">
          {actionError}
        </div>
      )}

      {tasks.length === 0 ? (
        <div className="assistant-settings-status">
          No standing tasks yet. Create one below.
        </div>
      ) : (
        <ul className="asst-task-list">
          {tasks.map((task) => {
            const busy = busyId === task.id
            return (
              <li key={task.id} className="asst-task-row">
                <div className="asst-task-row__main">
                  <div className="asst-task-row__name-col">
                    <span className="asst-task-row__name">{task.name}</span>
                    <span className="asst-task-row__interval">
                      {formatInterval(task.interval_seconds)}
                    </span>
                  </div>
                  <label className="asst-task-row__enabled">
                    <input
                      type="checkbox"
                      checked={task.enabled}
                      disabled={busy}
                      onChange={() => void handleToggleEnabled(task)}
                    />
                    <span>{task.enabled ? 'Enabled' : 'Paused'}</span>
                  </label>
                </div>

                <p className="asst-task-row__prompt">{task.prompt}</p>

                <div className="asst-task-row__meta">
                  <span>
                    Last run:{' '}
                    {task.last_run_at
                      ? `${formatTimestamp(task.last_run_at)} (${task.last_run_status ?? 'unknown'})`
                      : 'never'}
                  </span>
                  <span>Next run: {formatTimestamp(task.next_run_at)}</span>
                  <span>Runs: {task.run_count}</span>
                </div>

                {task.last_error && (
                  <div className="assistant-settings-status assistant-error">
                    {task.last_error}
                  </div>
                )}

                <div className="asst-task-row__actions">
                  <button
                    type="button"
                    className="assistant-settings-link-button"
                    onClick={() => handleOpenChat(task)}
                  >
                    Open chat
                  </button>
                  <button
                    type="button"
                    className="assistant-settings-link-button asst-danger-link"
                    disabled={busy}
                    onClick={() => void handleDelete(task)}
                  >
                    Delete
                  </button>
                </div>
              </li>
            )
          })}
        </ul>
      )}

      <div className="asst-task-create">
        <h3 className="asst-task-create__title">Create a standing task</h3>

        <label className="assistant-settings-field">
          <span>Name</span>
          <input
            type="text"
            value={name}
            onChange={(event) => setName(event.target.value)}
            placeholder="e.g. Nightly cluster check"
          />
        </label>

        <label className="assistant-settings-field">
          <span>Prompt</span>
          <textarea
            value={prompt}
            onChange={(event) => setPrompt(event.target.value)}
            rows={3}
            placeholder="What should the assistant do each time this task fires?"
          />
        </label>

        <label className="assistant-settings-field">
          <span>Interval</span>
          <div className="asst-task-create__interval-row">
            <input
              type="number"
              min={1}
              value={intervalValue}
              onChange={(event) =>
                setIntervalValue(Number(event.target.value) || 0)
              }
            />
            <select
              value={intervalUnit}
              onChange={(event) =>
                setIntervalUnit(event.target.value as IntervalUnit)
              }
            >
              <option value="minutes">minutes</option>
              <option value="hours">hours</option>
            </select>
          </div>
        </label>

        {createError && (
          <div className="assistant-settings-status assistant-error">
            {createError}
          </div>
        )}

        <div className="assistant-settings-footer">
          <button
            type="button"
            className="assistant-settings-save"
            disabled={
              creating || !name.trim() || !prompt.trim() || intervalValue <= 0
            }
            onClick={() => void handleCreate()}
          >
            {creating ? 'Creating…' : 'Create task'}
          </button>
        </div>
      </div>
    </div>
  )
}

export default TasksTab
