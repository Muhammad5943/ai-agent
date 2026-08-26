const fs = require('fs').promises;
const path = require('path');
const Task = require('../models/Task');

/**
 * TaskRepository handles persistence of tasks to a JSON file.
 */
class TaskRepository {
  /**
   * @param {string} filePath - Path to the JSON file for storage.
   */
  constructor(filePath) {
    this.filePath = filePath;
  }

  /**
   * Ensure the storage file exists, initialize with empty array if not.
   * @private
   */
  async _ensureFile() {
    try {
      await fs.access(this.filePath);
    } catch (error) {
      // File does not exist, create it with an empty array.
      await fs.writeFile(this.filePath, JSON.stringify([]), 'utf8');
    }
  }

  /**
   * Read all tasks from the storage file.
   * @returns {Promise<Task[]>}
   */
  async findAll() {
    await this._ensureFile();
    const data = await fs.readFile(this.filePath, 'utf8');
    const tasksArray = JSON.parse(data);
    return tasksArray.map(taskData => Task.fromObject(taskData));
  }

  /**
   * Find a task by its ID.
   * @param {string} id
   * @returns {Promise<Task|null>}
   */
  async findById(id) {
    const tasks = await this.findAll();
    return tasks.find(task => task.id === id) || null;
  }

  /**
   * Save a task. If the task exists, update it; otherwise, add it.
   * @param {Task} task
   * @returns {Promise<Task>}
   */
  async save(task) {
    const tasks = await this.findAll();
    const index = tasks.findIndex(t => t.id === task.id);
    if (index >= 0) {
      tasks[index] = task;
    } else {
      tasks.push(task);
    }
    await fs.writeFile(this.filePath, JSON.stringify(tasks.map(t => t.toObject()), null, 2), 'utf8');
    return task;
  }

  /**
   * Delete a task by its ID.
   * @param {string} id
   * @returns {Promise<boolean>} true if deleted, false if not found.
   */
  async deleteById(id) {
    const tasks = await this.findAll();
    const initialLength = tasks.length;
    const filteredTasks = tasks.filter(task => task.id !== id);
    if (filteredTasks.length === initialLength) {
      return false; // Not found
    }
    await fs.writeFile(this.filePath, JSON.stringify(filteredTasks.map(t => t.toObject()), null, 2), 'utf8');
    return true;
  }
}

module.exports = TaskRepository;